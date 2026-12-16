import AppKit
import BuferCore
import SwiftUI
import UniformTypeIdentifiers

enum AppLinkOpener {
    static func open(_ url: URL) -> Bool {
        return NSWorkspace.shared.open(url)
    }
}

struct FeedRow: Identifiable {
    let item: Metadata
    let clip: Clip
    let title: String
    let links: [URL]
    let thumbnail: CGImage?
    var id: String { item.id }
    fileprivate var identity: FeedIdentity {
        FeedIdentity(type: clip.kind.rawValue, bytes: clip.payload)
    }

    // Parsing, image decoding and link extraction are deliberately off the UI thread.
    static func load(_ item: Metadata, from desk: Desk) async throws -> FeedRow {
        let clip = try await desk.preview(item)
        try Task.checkCancellation()
        switch clip.kind {
        case .text:
            let text = String(decoding: clip.payload, as: UTF8.self)
            return FeedRow(item: item, clip: clip, title: Excerpt(clip).text,
                           links: WebLinks.extract(text), thumbnail: nil)
        case .png:
            let image = try Bitmap.decode(clip.payload, format: .png)
            guard let preview = Bitmap.thumbnail(image) else { throw Problem.invalid }
            return FeedRow(item: item, clip: clip, title: "PNG · \(image.width) × \(image.height)",
                           links: [], thumbnail: preview)
        }
    }
}

// Hashes accelerate Set lookup but do not decide equivalence. Data's
// Equatable compares every byte, so matching excerpts and hash collisions
// never merge two different decrypted clips.
fileprivate struct FeedIdentity: Hashable {
    let type: UInt8
    let bytes: Data
}

/// One remote timeline; no clipboard watcher, no second copy of the user's history.
/// Poll only while visible. A late GET cannot repopulate a closed or unpaired view.
@MainActor
final class SharedFeed: ObservableObject {
    enum Reachability: Equatable { case checking, online, offline }
    struct Notice: Equatable { let text: String; let error: Bool }
    @Published private(set) var rows: [FeedRow] = []
    @Published private(set) var selectedID: String?
    @Published private(set) var state: Reachability = .checking
    @Published private(set) var notice: Notice?
    @Published private(set) var working = false
    @Published private(set) var retry = false
    @Published private(set) var invalidCount = 0
    @Published private(set) var loading = false
    @Published var deleteID: String?
    @Published var chooseLinkID: String?
    var selected: FeedRow? { rows.first { $0.id == selectedID } }
    var deletingRevealsDuplicate: Bool {
        guard let id = deleteID, let row = cache[id] else { return false }
        let exact = row.identity
        return desk.remote.contains { $0.id != id && cache[$0.id]?.identity == exact }
    }
    private let desk: Desk
    private var cache = [String: FeedRow]()
    private var lastReadyMetadata = [Metadata]()
    private var session = UUID()
    private var poll: Task<Void, Never>?
    private var noticeTimer: Task<Void, Never>?
    private(set) var visible = false
    private var initialSelection = true
    var accessLost: (() -> Void)?

    init(desk: Desk) { self.desk = desk }

    func show() {
        guard desk.pairing != nil, !visible else { return }
        visible = true
        initialSelection = true
        state = .checking
        retry = desk.hasPendingShare
        restartPoll()
    }

    func hide(clear: Bool = false) {
        visible = false
        session = UUID()
        poll?.cancel()
        poll = nil
        noticeTimer?.cancel()
        notice = nil
        deleteID = nil
        chooseLinkID = nil
        selectedID = nil
        loading = false
        rows = []
        lastReadyMetadata = []
        if clear {
            cache.removeAll()
            invalidCount = 0
            retry = false
        }
    }

    func prune() {
        let current = Set(desk.remote.map(\.id))
        cache = cache.filter { current.contains($0.key) }
        if visible { publish() }
    }

    private func restartPoll() {
        guard visible else { return }
        poll?.cancel()
        session = UUID()
        let current = session
        poll = Task { [weak self] in
            while !Task.isCancelled {
                guard let self, self.visible, self.session == current else { return }
                await self.refreshOnce(session: current)
                let seconds: UInt64 = self.state == .offline ? 10 : 4
                do { try await Task.sleep(nanoseconds: seconds * 1_000_000_000) }
                catch { return }
            }
        }
    }

    private func publish() {
        // Metadata is newest first. Leave transport and raw UUIDs alone so
        // peers can see their uploads and retry/deletion stay per record.
        let ready = desk.remote.compactMap { cache[$0.id] }
        let metadata = ready.map(\.item)
        if metadata != lastReadyMetadata {
            lastReadyMetadata = metadata
            let prior = selected
            var seen = Set<FeedIdentity>()
            let updated = ready.filter { seen.insert($0.identity).inserted }
            if rows.map(\.item) != updated.map(\.item) { rows = updated }
            if let prior, !rows.contains(where: { $0.id == prior.id }) {
                selectedID = rows.first(where: { $0.identity == prior.identity })?.id
            }
        }
        // Cached older items may render before the new first row finishes decrypting.
        // Never skip over the pending first row when choosing the initial selection.
        if initialSelection, let first = rows.first,
           first.id == desk.remote.first?.id || !loading {
            selectedID = first.id
            initialSelection = false
        }
        if selectedID != nil, selected == nil { selectedID = nil }
        if let id = deleteID, !rows.contains(where: { $0.id == id }) { deleteID = nil }
        if let id = chooseLinkID, !rows.contains(where: { $0.id == id }) { chooseLinkID = nil }
    }

    private func refreshOnce(session active: UUID) async {
        guard visible, session == active else { return }
        do {
            try await desk.refresh()
            guard visible, session == active else { return }
            if state != .online { state = .online }
            let items = desk.remote
            let metadata = Dictionary(uniqueKeysWithValues: items.map { ($0.id, $0) })
            cache = cache.filter { metadata[$0.key] == $0.value.item }
            let missing = items.filter { cache[$0.id] == nil }
            if loading != !missing.isEmpty { loading = !missing.isEmpty }
            publish()
            var invalid = 0
            // Fetch in bounded batches; never create 50 concurrent sessions.
            for start in stride(from: 0, to: missing.count, by: 3) {
                try Task.checkCancellation()
                let batch = missing[start..<min(start + 3, missing.count)]
                let results = try await withThrowingTaskGroup(of: FeedRow?.self) { group in
                    for item in batch {
                        group.addTask { [desk] in
                            do { return try await FeedRow.load(item, from: desk) }
                            catch Problem.missing { return nil }
                            catch Problem.invalid { return nil }
                            catch Problem.concealed { return nil }
                            catch Problem.oversized { return nil }
                            catch Problem.integrity { return nil }
                        }
                    }
                    var result = [FeedRow]()
                    for try await row in group { if let row { result.append(row) } }
                    return result
                }
                guard visible, session == active else { return }
                invalid += batch.count - results.count
                for row in results where desk.remote.contains(row.item) { cache[row.id] = row }
                publish()
            }
            if invalidCount != invalid { invalidCount = invalid }
            if loading { loading = false; publish() }
        } catch {
            guard session == active, visible, !Task.isCancelled else { return }
            loading = false
            if (error as? Problem) == .rejected { revoke(); return }
            state = .offline
            desk.prune()
            prune()
            // Never disclose the URL, bearer or server response in an error.
            showNotice((error as? Problem ?? .unavailable).localizedDescription, error: true)
        }
    }

    private func revoke() {
        hide(clear: true)
        accessLost?()
    }

    func showNotice(_ text: String, error: Bool = false) {
        noticeTimer?.cancel()
        notice = Notice(text: text, error: error)
        noticeTimer = Task { [weak self] in
            do { try await Task.sleep(nanoseconds: error ? 5_000_000_000 : 1_800_000_000) }
            catch { return }
            self?.notice = nil
        }
    }

    private func report(_ error: Error) {
        if (error as? Problem) == .rejected { revoke(); return }
        showNotice((error as? Problem ?? .unavailable).localizedDescription, error: true)
    }

    func paste(retrying: Bool = false) {
        guard visible, !working, desk.pairing != nil, retry == retrying else { return }
        working = true
        deleteID = nil
        chooseLinkID = nil
        Task {
            defer { working = false }
            do {
                try await desk.pasteToFeed(retry: retrying)
                retry = false
                if visible {
                    initialSelection = true
                    showNotice("В общей ленте")
                    restartPoll()
                }
            } catch {
                retry = desk.hasPendingShare
                report(error)
            }
        }
    }

    func discardRetry() {
        guard !working else { return }
        desk.cancelShareRetry()
        retry = false
        notice = nil
    }

    func move(_ step: Int) {
        guard visible, !rows.isEmpty else { return }
        let current = rows.firstIndex { $0.id == selectedID }
        let next = current.map { $0 + step } ?? (step > 0 ? 0 : rows.count - 1)
        guard rows.indices.contains(next) else { return }
        initialSelection = false
        selectedID = rows[next].id
        deleteID = nil
        chooseLinkID = nil
    }

    private func current(_ row: FeedRow) -> Bool {
        guard visible, desk.pairing != nil else { return false }
        desk.prune()
        guard desk.remote.contains(row.item), rows.contains(where: { $0.item == row.item }) else {
            prune()
            showNotice("Запись больше недоступна", error: true)
            return false
        }
        initialSelection = false
        selectedID = row.id
        return true
    }

    @discardableResult
    func copy(_ row: FeedRow) -> Bool {
        guard current(row) else { return false }
        do {
            try desk.copy(row.clip)
            showNotice("Скопировано")
            return true
        } catch { report(error); return false }
    }

    func open(_ row: FeedRow, at index: Int? = nil, using opener: (URL) -> Bool = { AppLinkOpener.open($0) }) {
        guard current(row), !row.links.isEmpty else { return }
        if index == nil && row.links.count > 1 {
            chooseLinkID = row.id
            return
        }
        let n = index ?? 0
        guard row.links.indices.contains(n),
              let link = WebLinks.validated(row.links[n].absoluteString) else { return }
        chooseLinkID = nil
        if !opener(link) { showNotice("Не удалось открыть ссылку", error: true) }
    }

    func savePNG(_ row: FeedRow) {
        guard current(row), row.clip.kind == .png else { return }
        let panel = NSSavePanel()
        panel.allowedContentTypes = [.png]
        panel.nameFieldStringValue = "BuferTURN.png"
        panel.canCreateDirectories = true
        let png = row.clip.payload
        panel.begin { [weak self] result in
            guard result == .OK, let url = panel.url else { return }
            do {
                try png.write(to: url, options: .atomic)
                self?.showNotice("PNG сохранён")
            } catch {
                let alert = NSAlert()
                alert.messageText = "Не удалось сохранить PNG"
                alert.informativeText = "Проверьте доступ к выбранной папке и свободное место."
                alert.runModal()
            }
        }
    }

    func requestDelete(_ row: FeedRow) {
        guard !working, current(row) else { return }
        chooseLinkID = nil
        deleteID = row.id
    }

    func removeConfirmed() {
        guard !working, let id = deleteID, let row = cache[id], current(row) else { return }
        deleteID = nil
        working = true
        Task {
            defer { working = false }
            do {
                try await desk.delete(row.item)
                cache[id] = nil
                if visible {
                    publish()
                    showNotice("Удалено у всех")
                    restartPoll()
                }
            } catch { report(error) }
        }
    }
}
