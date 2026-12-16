import AppKit
import SwiftUI
import Testing
@testable import BuferCore
@testable import BuferTURN

private func token() -> String {
    Data((0..<32).map { _ in UInt8.random(in: 0...255) }).base64URL
}

@MainActor private final class Room {
    let seed = token()
    var invitation: String { "ct2." + seed + "." + token() }
    var authorized = true
    var offline = false
    var activations = 0
    var lostPUT = false
    var gets = 0
    var delayNextGET = false
    var completeGET: (() -> Void)?
    var puts = [(String, Data)]()
    var objects = [(String, Data, Int64)]()
    private var clock = Int64(Date().timeIntervalSince1970 * 1000) - 5_000

    func join(_ desk: Desk) throws {
        let pairing = try Pairing(server: "https://clipboard.example.invalid",
                                  code: "dt2." + seed + "." + token())
        desk.configure(Relay(pairing: pairing, perform: respond))
    }

    func respond(_ request: URLRequest, _ limit: Int) async throws -> (Int, Data) {
        if offline { throw URLError(.notConnectedToInternet) }
        guard authorized else { return (401, Data()) }
        let url = try #require(request.url)
        switch (request.httpMethod, url.lastPathComponent) {
        case ("PUT", "device"):
            activations += 1
            return (201, Data())
        case ("GET", "clips"):
            let items: [[String:Any]] = objects.map { ["id": $0.0, "size": $0.1.count, "createdAt": $0.2] }
            return (200, try JSONSerialization.data(withJSONObject: ["items":items]))
        case ("GET", let id):
            gets += 1
            if delayNextGET {
                delayNextGET = false
                await withCheckedContinuation { continuation in
                    completeGET = { continuation.resume() }
                }
            }
            guard let value = objects.first(where: { $0.0 == id }) else { return (404, Data()) }
            return (200, value.1)
        case ("PUT", let id):
            let data = try #require(request.httpBody)
            puts.append((id,data))
            if let old = objects.first(where: { $0.0 == id }) { return (old.1 == data ? 204 : 409, Data()) }
            clock += 1
            objects.insert((id, data, clock), at: 0)
            if lostPUT {
                lostPUT = false
                throw URLError(.networkConnectionLost)
            }
            return (201, Data())
        case ("DELETE", let id):
            objects.removeAll { $0.0 == id }
            return (204, Data())
        default: throw Problem.invalidResponse
        }
    }
}

@MainActor private final class TestBoard: BuferCore.Pasteboard {
    var payload: Clip?
    var reads = 0
    var writes: [Clip] = []
    func read() throws -> Clip {
        reads += 1
        guard let payload else { throw Problem.empty }
        return payload
    }
    func write(_ value: Clip) throws { writes.append(value) }
}

@Suite(.serialized) @MainActor
final class SharedFeedTests {
    private func settle(_ condition: () -> Bool) async throws {
        for _ in 0..<500 {
            if condition() { return }
            try await Task.sleep(nanoseconds: 10_000_000)
        }
        try #require(condition(), "The feed did not settle within five seconds")
    }

    private func text(_ value: String) throws -> Clip { try Clip(kind: .text, payload: Data(value.utf8)) }

    private func image() throws -> Clip {
        let frame = CGRect(x: 0, y: 0, width: 72, height: 48)
        let space = try #require(CGColorSpace(name: CGColorSpace.sRGB))
        let ctx = try #require(CGContext(data: nil, width: 72, height: 48, bitsPerComponent: 8,
                                         bytesPerRow: 0, space: space,
                                         bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue))
        ctx.setFillColor(CGColor(red: 0.94, green: 0.27, blue: 0.24, alpha: 1))
        ctx.fill(frame)
        ctx.setFillColor(CGColor(red: 1, green: 0.94, blue: 0.86, alpha: 1))
        for x in 0..<6 { for y in 0..<4 where (x+y).isMultiple(of:2) {
            ctx.fill(CGRect(x: x*12, y: y*12, width: 12, height: 12))
        }}
        let bitmap = NSBitmapImageRep(cgImage: try #require(ctx.makeImage()))
        let data = try #require(bitmap.representation(using: .png, properties: [:]))
        return try Clip(kind: .png, payload: data)
    }

    @Test func noReadUntilExplicitPasteAndLostResponseReusesCiphertext() async throws {
        let room = Room(), board = TestBoard()
        let desk = Desk(board: board)
        let feed = SharedFeed(desk: desk)
        defer { feed.hide(clear: true) }
        try room.join(desk)
        feed.show()
        try await settle { feed.state == .online }
        #expect(board.reads == 0)
        #expect(board.writes.isEmpty)
        board.payload = try text("проверка первой передачи")
        room.lostPUT = true
        feed.paste()
        try await settle { !feed.working }
        #expect(feed.retry)
        #expect(board.reads == 1)
        #expect(room.puts.count == 1)
        #expect(desk.history.rows.isEmpty)
        board.payload = try text("этот другой текст не должен попасть в повтор")
        feed.paste(retrying: true)
        try await settle { !feed.working && feed.rows.count == 1 }
        #expect(!feed.retry)
        #expect(board.reads == 1)
        #expect(room.puts.count == 2)
        #expect(room.puts[0].0 == room.puts[1].0)
        #expect(room.puts[0].1 == room.puts[1].1)
        #expect(feed.rows.first?.title == "проверка первой передачи")
        #expect(room.puts[0].1.range(of: Data("проверка".utf8)) == nil)
        #expect(desk.history.rows.isEmpty)
        board.payload = try text(room.invitation)
        feed.paste()
        try await settle { !feed.working }
        #expect(room.puts.count == 2)
        #expect(feed.notice?.error == true)
    }

    @Test func twoClientsTextPNGLinksDeletionNoPersonalPasteboard() async throws {
        let room = Room()
        let source = TestBoard()
        let board = NSPasteboard.withUniqueName()
        defer { board.releaseGlobally() }
        let a = Desk(board: source), b = Desk(board: SystemBoard(board))
        try room.join(a)
        try room.join(b)
        let feed = SharedFeed(desk: b)
        defer { feed.hide(clear: true) }
        let png = try image()
        let link = try text("Читайте https://example.org/a и https://example.org/b")
        let plain = try text("Привет с другого устройства 👋")
        let original = board.changeCount
        for clip in [plain, png, link] {
            source.payload = clip
            try await a.pasteToFeed()
        }
        feed.show()
        try await settle { feed.rows.count == 3 && !feed.loading }
        #expect(board.changeCount == original)
        #expect(feed.rows.map(\.clip) == [link, png, plain])
        #expect(feed.selectedID == feed.rows.first?.id)
        #expect(feed.rows[1].thumbnail != nil)
        var opened = [URL]()
        let linked = feed.rows[0]
        feed.open(linked) { opened.append($0); return true }
        #expect(opened.isEmpty)
        #expect(feed.chooseLinkID == linked.id)
        feed.open(linked, at: 1) { opened.append($0); return true }
        #expect(opened.map(\.absoluteString) == ["https://example.org/b"])
        #expect(board.changeCount == original)
        feed.move(1)
        let selected = try #require(feed.selected)
        #expect(feed.copy(selected))
        #expect(board.data(forType: .png) == png.payload)
        #expect(feed.copy(feed.rows[2]))
        #expect(board.string(forType: .string) == "Привет с другого устройства 👋")
        let oldPlain = feed.rows[2].id
        feed.paste()
        try await settle { !feed.working && feed.rows.count == 3 && feed.rows.first?.clip == plain }
        #expect(feed.rows.first?.id != oldPlain)
        #expect(feed.rows.filter { $0.clip == plain }.count == 1)
        try await a.refresh()
        let first = try #require(a.remote.first)
        let retrieved = try await a.preview(first)
        #expect(retrieved == plain)
        #expect(a.remote.count == 4)
        #expect(room.objects.count == 4)
        let rawOld = try #require(a.remote.first(where: { $0.id == oldPlain }))
        let rawOriginal = try await a.preview(rawOld)
        #expect(rawOriginal == plain)
        #expect(b.history.rows.isEmpty)
        feed.deleteID = linked.id
        #expect(!feed.deletingRevealsDuplicate)
        feed.removeConfirmed()
        try await settle { !feed.working && feed.rows.count == 2 }
        #expect(!feed.copy(linked))
        #expect(room.objects.count == 3)
        let gets = room.gets
        feed.hide()
        #expect(feed.rows.isEmpty)
        feed.show()
        try await settle { feed.rows.count == 2 && !feed.loading }
        #expect(room.gets == gets)
    }

    @Test func newestExactPayloadWinsWithoutMergingMatchingExcerpts() async throws {
        let room = Room(), board = TestBoard()
        let desk = Desk(board: board)
        let feed = SharedFeed(desk: desk)
        defer { feed.hide(clear: true) }
        try room.join(desk)
        let prefix = String(repeating: "общий фрагмент ", count: 100)
        let a = try text(prefix + "первый хвост")
        let b = try text(prefix + "второй хвост")
        let image = try self.image()
        #expect(Excerpt(a).text == Excerpt(b).text)
        #expect(a != b)
        for clip in [a, b, image, a, image] {
            board.payload = clip
            try await desk.pasteToFeed()
        }
        let raw = room.objects.map { $0.0 }
        #expect(raw.count == 5)
        feed.show()
        try await settle { !feed.loading && feed.rows.count == 3 }
        #expect(feed.rows.map(\.id) == [raw[0], raw[1], raw[3]])
        #expect(feed.rows.map(\.clip) == [image, a, b])
        #expect(desk.remote.count == 5)
        #expect(room.objects.count == 5)
        #expect(board.reads == 5)
        #expect(board.writes.isEmpty)
        let latest = try #require(feed.rows.first)
        feed.requestDelete(latest)
        #expect(feed.deletingRevealsDuplicate)
        feed.removeConfirmed()
        #expect(!feed.deletingRevealsDuplicate)
        try await settle { !feed.working && feed.rows.count == 3 && feed.rows.first?.id == raw[1] }
        #expect(feed.rows.map(\.id) == [raw[1], raw[2], raw[3]])
        #expect(room.objects.map { $0.0 } == Array(raw.dropFirst()))
        #expect(!feed.copy(latest))
    }

    @Test func revocationStopsPollingAndRemovesCachedRows() async throws {
        let room = Room(), board = TestBoard()
        let desk = Desk(board: board)
        try room.join(desk)
        board.payload = try text("тест отзыва")
        try await desk.pasteToFeed()
        let model = PanelModel(desk: desk, store: ConnectionStore(service: UUID().uuidString), transport: room.respond)
        model.remember = false
        model.show()
        try await settle { model.feed.rows.count == 1 }
        let previous = try #require(model.feed.rows.first)
        model.hide()
        room.authorized = false
        model.show()
        try await settle { !model.paired && !model.busy }
        #expect(model.error)
        #expect(!model.feed.visible)
        #expect(model.feed.rows.isEmpty)
        #expect(!model.feed.copy(previous))
        #expect(board.writes.isEmpty)
        #expect(board.reads == 1)
    }

    @Test func physicalShortcutsOnlyOperateOnTheActiveFeed() async throws {
        _ = NSApplication.shared
        let room = Room(), board = TestBoard()
        let desk = Desk(board: board)
        let model = PanelModel(desk: desk, store: ConnectionStore(service: UUID().uuidString), transport: room.respond)
        defer { model.hide() }
        var closed = false, quit = false
        var opened = [URL]()
        func hit(_ code: UInt16, _ flags: NSEvent.ModifierFlags = .command,
                 editing: Bool = false, held: Bool = false) -> Bool {
            guard let event = NSEvent.keyEvent(with: .keyDown, location: .zero, modifierFlags: flags,
                                               timestamp: 0, windowNumber: 0, context: nil,
                                               characters: "м", charactersIgnoringModifiers: "м",
                                               isARepeat: held, keyCode: code)
            else { return false }
            return PanelKeys.handle(event, model: model, editing: editing,
                                    close: { closed = true }, quit: { quit = true },
                                    open: { opened.append($0); return true })
        }
        #expect(!hit(9, editing: true))
        #expect(!hit(9))
        #expect(board.reads == 0)
        try room.join(desk)
        model.remember = false
        model.show()
        let feed = model.feed
        try await settle { feed.state == .online }
        #expect(!hit(9, editing: true))
        #expect(!hit(9, [.command, .shift]))
        #expect(hit(9, held: true))
        #expect(board.reads == 0)
        board.payload = try text("Первый")
        #expect(hit(9))
        #expect(hit(12))
        #expect(!quit)
        try await settle { !feed.working && feed.rows.count == 1 }
        board.payload = try text("https://example.org/demo")
        #expect(hit(9))
        try await settle { !feed.working && feed.rows.count == 2 }
        #expect(feed.selectedID == feed.rows.first?.id)
        #expect(hit(31))
        #expect(opened.map(\.absoluteString) == ["https://example.org/demo"])
        #expect(board.writes.isEmpty)
        #expect(hit(125, []))
        #expect(hit(8))
        #expect(board.writes.count == 1)
        #expect(board.writes.first == feed.rows.last?.clip)
        #expect(hit(126, []))
        #expect(hit(36, []))
        #expect(board.writes.count == 2)
        #expect(board.writes.last == feed.rows.first?.clip)
        feed.requestDelete(feed.rows[1])
        #expect(feed.selectedID == feed.deleteID)
        #expect(!hit(9))
        #expect(hit(53, []))
        #expect(feed.deleteID == nil)
        #expect(!closed)
        #expect(hit(43))
        #expect(!feed.visible)
        #expect(!hit(9))
        #expect(board.reads == 2)
        #expect(hit(53, []))
        #expect(feed.visible)
        #expect(!closed)
        #expect(hit(43))
        model.hide()
        model.show()
        #expect(feed.visible)
        #expect(hit(53, []))
        #expect(closed)
        #expect(hit(12))
        #expect(quit)
        model.hide()
        #expect(!hit(9))
        #expect(board.reads == 2)
    }

    @Test func cancelledResponseCannotRestoreHiddenOrPreviousDeviceRows() async throws {
        let room = Room(), board = TestBoard()
        let desk = Desk(board: board)
        try room.join(desk)
        board.payload = try text("Запись прежней группы")
        try await desk.pasteToFeed()
        let feed = SharedFeed(desk: desk)
        defer { feed.hide(clear: true) }
        room.delayNextGET = true
        feed.show()
        try await settle { room.gets == 1 }
        feed.hide(clear: true)
        desk.configure(nil)
        let secondRoom = Room()
        try secondRoom.join(desk)
        feed.show()
        try await settle { feed.state == .online }
        room.completeGET?()
        try await Task.sleep(nanoseconds: 50_000_000)
        #expect(feed.rows.isEmpty)
        #expect(desk.remote.isEmpty)
        #expect(board.reads == 1)
        #expect(board.writes.isEmpty)
    }

    @Test func enrollmentDraftSurvivesBlurUntilCancelOrSuccess() async throws {
        let room = Room(), board = TestBoard()
        let model = PanelModel(desk: Desk(board: board), store: ConnectionStore(service: UUID().uuidString), transport: room.respond)
        defer { model.hide() }
        model.show()
        try await settle { !model.busy }
        let address = "https://clipboard.example.invalid"
        let invite = room.invitation
        #expect(!model.canConnect)
        model.server = address
        model.hide()
        model.show()
        #expect(model.server == address)
        #expect(model.code.isEmpty)
        #expect(!model.canConnect)
        model.code = " "
        model.connect()
        #expect(!model.canConnect)
        #expect(room.activations == 0)
        model.code = "not-a-code"
        model.connect()
        #expect(model.error)
        #expect(model.code == "not-a-code")
        #expect(room.activations == 0)
        model.code = invite
        model.remember = false
        model.connect()
        #expect(model.confirm == .temporary)
        model.hide()
        model.show()
        #expect(model.confirm == nil)
        #expect(model.server == address)
        #expect(model.code == invite)
        #expect(room.activations == 0)
        model.cancelEnrollment()
        #expect(model.code.isEmpty)
        #expect(model.server.isEmpty)
        #expect(!model.canConnect)
        model.server = address
        model.code = invite
        model.connect()
        model.connect()
        try await settle { model.paired && model.feed.state == .online }
        #expect(model.code.isEmpty)
        #expect(model.server == address)
        #expect(room.activations == 1)
        #expect(board.reads == 0)
    }


    @Test func testPreviewPixelsAreBoundedWithoutChangingTheSource() throws {
        let space = try #require(CGColorSpace(name: CGColorSpace.sRGB))
        let ctx = try #require(CGContext(data: nil, width: 768, height: 576, bitsPerComponent: 8,
                                         bytesPerRow: 0, space: space,
                                         bitmapInfo: CGImageAlphaInfo.noneSkipLast.rawValue))
        ctx.setFillColor(red: 0.94, green: 0.27, blue: 0.24, alpha: 1)
        ctx.fill(CGRect(x:0,y:0,width:768,height:576))
        let source = try #require(ctx.makeImage())
        let small = try #require(Bitmap.thumbnail(source))
        #expect(source.width == 768 && source.height == 576)
        #expect(small.width == 120 && small.height == 90)
    }

    @Test func offlineFeedRetainsKnownRowsAndNeverRegrantsOrReadsClipboard() async throws {
        let room = Room(), board = TestBoard()
        let desk = Desk(board: board)
        let model = PanelModel(desk: desk, store: ConnectionStore(service: UUID().uuidString), transport: room.respond)
        try room.join(desk)
        board.payload = try text("Синтетическая запись для офлайн")
        try await desk.pasteToFeed()
        let saved = try #require(desk.pairing)
        model.remember = false
        model.show()
        defer { model.hide() }
        try await settle { model.feed.rows.count == 1 }
        #expect(model.feed.rows.first?.title == "Синтетическая запись для офлайн")
        model.hide()
        room.offline = true
        model.show()
        try await settle { model.feed.state == .offline }
        #expect(model.paired)
        #expect(desk.pairing?.fingerprint == saved.fingerprint)
        #expect(model.feed.rows.count == 1)
        #expect((room.activations == 0) && (board.reads == 1) && board.writes.isEmpty)
        let previous = try #require(model.feed.rows.first)
        #expect(model.feed.copy(previous))
        model.hide()
        room.offline = false
        model.show()
        try await settle { model.feed.state == .online && model.feed.rows.count == 1 }
        #expect(desk.pairing?.fingerprint == saved.fingerprint)
        #expect((room.activations == 0) && (board.reads == 1) && (board.writes.count == 1))
    }

    @Test func actualPanelLayoutWithoutPersonalClipboard() async throws {
        _ = NSApplication.shared
        let room = Room(), board = TestBoard(), source = TestBoard()
        let desk = Desk(board: board), peer = Desk(board: source)
        let model = PanelModel(desk: desk, store: ConnectionStore(service: UUID().uuidString), transport: room.respond)
        defer { model.hide() }
        try await requireLayout(model)
        try room.join(peer)
        model.choose(.settings)
        model.remember = false
        model.server = "https://clipboard.example.invalid"
        model.code = room.invitation
        model.connect()
        model.connect()
        try await settle { model.paired && !model.busy }
        model.show()
        try await settle { model.feed.state == .online }
        try await requireLayout(model)
        model.hide()
        let clips = try [
            text("Встреча в пятницу, 16:00"),
            text("Текст с телефона"),
            text("https://github.com/cveloy102/buferturn-app"),
            image(), text("Забрать пакет и проверить установку на Mac"),
            text("https://example.org/demo?project=buferturn")
        ]
        for clip in clips {
            source.payload = clip
            try await peer.pasteToFeed()
        }
        model.show()
        try await settle { model.feed.rows.count == clips.count }
        try await requireLayout(model)
        model.choose(.settings)
        try await requireLayout(model)
        #expect(board.reads == 0)
        #expect(board.writes.isEmpty)
    }

    private func requireLayout(_ model: PanelModel) async throws {
        let view = NSHostingView(rootView: Panel(model: model) {})
        let rect = CGRect(origin: .zero, size: Panel.size)
        let window = NSWindow(contentRect: rect, styleMask: [.borderless], backing: .buffered, defer: false)
        window.contentView = view
        view.frame = rect
        view.layoutSubtreeIfNeeded()
        #expect(view.fittingSize == Panel.size)
    }
}
