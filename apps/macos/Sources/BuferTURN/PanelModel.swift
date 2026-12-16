import AppKit
import BuferCore
import SwiftUI

@MainActor
final class PanelModel: ObservableObject {
    enum Tab: Int { case local = 1, remote, settings }
    enum Confirmation: Equatable {
        case clear, forget, delete(String), send(String), enableArchive, disableArchive, temporary
    }

    let desk: Desk
    private var presented = false
    private(set) lazy var feed: SharedFeed = {
        let value = SharedFeed(desk: desk)
        value.accessLost = { [weak self] in
            self?.run { throw Problem.rejected }
        }
        return value
    }()

    /// The legacy storage/transport entry points remain available for migration
    /// tests. The production popover has a single route into a single shared feed.
    private func syncPresentation() {
        if presented && paired && tab != .settings && !paused {
            if !busy { feed.show() }
        } else if feed.visible || !paired { feed.hide(clear: !paired) }
    }
    let archive: ArchiveState
    private let store: ConnectionStore
    private let transport: Relay.Transport
    private let preferences: UserDefaults?
    private let login: (any LoginControl)?
    private var pendingEnrollment: Enrollment?
    private static let pauseKey = "BuferTURN.Paused"
    var pauseChanged: ((Bool) -> Void)?
    private var triedRestore = false
    private var presentation = UUID()
    private var confirmTimer: Task<Void, Never>?

    @Published private(set) var tab: Tab = .local
    @Published private(set) var busy = false
    @Published private(set) var paused: Bool
    @Published private(set) var loginState: LoginState = .unavailable
    @Published private(set) var message = "Только по кнопке. Без фонового чтения."
    @Published private(set) var error = false
    @Published private(set) var keychainIssue = false
    @Published private(set) var localID: String?
    @Published private(set) var remoteItem: Metadata?
    @Published private(set) var preview: Clip?
    @Published private(set) var confirm: Confirmation?
    @Published var server = ""
    @Published var code = ""
    @Published var remember = true
    @Published var query = "" {
        didSet {
            guard query != oldValue else { return }
            cancelConfirmation()
            if !filtered.contains(where: { $0.id == localID }) { localID = nil }
        }
    }

    var filtered: [Entry] {
        let term = query.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !term.isEmpty else { return desk.history.rows }
        return desk.history.rows.filter { Excerpt($0.clip).text.localizedCaseInsensitiveContains(term) }
    }
    var localEntry: Entry? { desk.history.rows.first { $0.id == localID } }
    var selected: Clip? {
        switch tab {
        case .local: return localEntry?.clip
        case .remote: return preview
        case .settings: return nil
        }
    }
    var paired: Bool { desk.pairing != nil }
    var retrying: Bool { pendingEnrollment != nil }
    var hasEnrollmentDraft: Bool { !server.isEmpty || !code.isEmpty || retrying }
    var canConnect: Bool {
        !paired && !keychainIssue && !busy &&
        (retrying || (!server.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty &&
                      !code.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty))
    }
    var loginRequested: Bool { loginState == .enabled || loginState == .approval }
    var selectedID: String? { tab == .local ? localID : remoteItem?.id }

    init(desk: Desk, store: ConnectionStore, vault: HistoryVault? = nil,
         preferences: UserDefaults? = nil, login: (any LoginControl)? = nil,
         transport: @escaping Relay.Transport) {
        self.desk = desk
        self.store = store
        self.archive = ArchiveState(vault: vault)
        self.transport = transport
        self.preferences = preferences
        self.login = login
        self.paused = preferences?.bool(forKey: Self.pauseKey) ?? false
    }

    convenience init() {
        let store = ConnectionStore.application
        let directory = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask).first
        let vault = directory.map { store.vault(in: $0.appendingPathComponent(store.service, isDirectory: true)) }
        self.init(desk: Desk(board: SystemBoard()), store: store, vault: vault,
                  preferences: nil, login: MacLoginItem(), transport: MacTransport.fetch)
    }

    func togglePause() {
        guard !busy else { return }
        paused.toggle()
        preferences?.set(paused, forKey: Self.pauseKey)
        pauseChanged?(paused)
        cancelConfirmation()
        code = ""
        preview = nil
        remoteItem = nil
        if paused {
            switchTab(.local)
            status("Пауза до снятия. Доступны копирование и очистка истории Mac.")
        } else { status("Пауза снята. Чтение и обмен только по кнопке.") }
    }

    func setLogin(_ enabled: Bool) {
        guard !busy, let login, loginState != .unavailable, enabled != loginRequested else { return }
        cancelConfirmation()
        do {
            try login.setEnabled(enabled)
            loginState = login.state
            switch (enabled, loginState) {
            case (true, .enabled): status("BuferTURN запустится при входе на Mac.")
            case (false, .disabled): status("Автозапуск выключен.")
            case (true, .approval): status("Подтвердите автозапуск в настройках macOS.")
            default: failure(Problem.loginItem)
            }
        } catch {
            loginState = login.state
            failure(Problem.loginItem)
        }
    }

    func openLoginSettings() { login?.openSettings() }

    private func status(_ text: String) {
        error = false
        message = text
    }

    private func failure(_ cause: Error) {
        error = true
        // Never show URLs, codes, clipboard content, or arbitrary HTTP errors in diagnostics.
        message = (cause as? Problem ?? Problem.unavailable).localizedDescription
    }

    private func run(_ progress: String = "Связь с сервером…",
                     _ action: @escaping @MainActor () async throws -> Void) {
        guard !busy else { return }
        busy = true
        cancelConfirmation()
        status(progress)
        Task {
            defer { busy = false; syncPresentation() }
            do { try await action() }
            catch Problem.rejected {
                // A revoked device must not keep showing old previews or replay
                // pending uploads. The user's independent local archive stays intact.
                let saved = paired && remember
                desk.configure(nil)
                pendingEnrollment = nil
                switchTab(.settings)
                if saved {
                    do { try await Task.detached { [store] in try store.forget() }.value }
                    catch { keychainIssue = true }
                }
                failure(Problem.rejected)
            }
            catch { failure(error) }
        }
    }

    func enableArchive() {
        guard !busy, tab == .settings,
              confirmed(.enableArchive, message: "Шифровать и сохранять на этом Mac текущие и новые записи?") else { return }
        run("Создание зашифрованной истории…") { [self] in
            try await archive.enable(desk)
            status("История Mac зашифрована. Ключ в Связке ключей.")
        }
    }

    func disableArchive() {
        guard !busy, tab == .settings,
              confirmed(.disableArchive, message: "Удалить архив и ключ? Записи в памяти останутся до выхода.") else { return }
        run("Удаление зашифрованной истории…") { [self] in
            try await archive.disable()
            status("Архив и ключ удалены. Сервер не изменён.")
        }
    }

    func retryArchive() {
        guard !busy, tab == .settings else { return }
        run("Проверка зашифрованной истории…") { [self] in
            if archive.mode == .readFailed {
                guard desk.history.rows.isEmpty else { throw Problem.archive }
                try await archive.restore(desk)
            } else { try await archive.persist(desk, retry: true) }
            status(archive.mode == .enabled ? "История Mac доступна." : "Архив не найден.")
        }
    }

    private func localChange(_ result: String) {
        if archive.needsAttention { failure(Problem.archive); return }
        guard archive.changed(desk) else { status(result); return }
        run("Сохранение истории Mac…") { [self] in
            try await archive.persist(desk)
            status(result)
        }
    }

    func show() {
        presented = true
        loginState = login?.state ?? .unavailable
        prune(flush: true)
        if !triedRestore { restore() }
        syncPresentation()
    }

    func restore() {
        guard !busy, !paired else { return }
        let first = !triedRestore
        triedRestore = true
        run("Проверка Связки ключей…") { [self, store] in
            if first { try? await archive.restore(desk) }
            do {
                let saved = try await Task.detached { try store.load() }.value
                keychainIssue = false
                if let saved {
                    desk.configure(Relay(pairing: saved, perform: transport))
                    server = saved.base.absoluteString
                    remember = true
                    status("Код загружен. Сеть и буфер не запрашивались.")
                } else { status("Только по кнопке. Без фонового чтения.") }
                if archive.needsAttention { failure(Problem.archive) }
            } catch {
                keychainIssue = true
                throw Problem.keychain
            }
        }
    }

    func choose(_ next: Tab) {
        guard !busy, !feed.working else { return }
        switchTab(next)
    }

    private func switchTab(_ next: Tab) {
        defer { syncPresentation() }
        if next == .settings { loginState = login?.state ?? .unavailable }
        cancelConfirmation()
        query = ""
        preview = nil
        remoteItem = nil
        tab = next
        if next == .remote && paused {
            tab = .local
            status("Снимите паузу для обмена.")
        } else if next == .remote && !paired {
            tab = .settings
            status("Подключите устройство для обмена.")
        } else {
            switch next {
            case .local:
                if archive.needsAttention { failure(Problem.archive) }
                else { status(archive.mode == .enabled ? "На Mac · история зашифрована." : "На Mac · история в памяти до выхода.") }
            case .remote: status("Выберите запись или обновите список.")
            case .settings: status("Содержимое шифруется на устройстве.")
            }
        }
    }

    func prune(flush: Bool = false) {
        desk.prune()
        feed.prune()
        // Never silently retarget a send/copy command when the old choice expires.
        if localID != nil && localEntry == nil { localID = nil; cancelConfirmation() }
        if let item = remoteItem, !desk.remote.contains(item) {
            remoteItem = nil
            preview = nil
            cancelConfirmation()
        }
        if flush, !busy, archive.changed(desk) { localChange("Устаревшие записи удалены.") }
        objectWillChange.send()
    }

    func hide() {
        presented = false
        feed.hide()
        if paired, tab == .settings { tab = .local }
        presentation = UUID()
        // The menu-bar popover is transient. Switching to another window to
        // get a code is not an explicit cancellation; both fields stay in RAM.
        // In-flight requests are retained as before for safe retries.
        query = ""
        cancelConfirmation()
        preview = nil
        remoteItem = nil
    }

    func cancelEnrollment() {
        guard !busy, !paired else { return }
        pendingEnrollment = nil
        server = ""
        code = ""
        cancelConfirmation()
        status("Подключение отменено. Для новой попытки может понадобиться новый код.")
    }


    func connect() {
        guard !paused, canConnect else { return }
        let address = server.trimmingCharacters(in: .whitespacesAndNewlines)
        let request: Enrollment
        if let pendingEnrollment {
            request = pendingEnrollment
        } else {
            do {
                request = try Enrollment(server: address, invitation: code.trimmingCharacters(in: .whitespacesAndNewlines))
            } catch {
                failure(error)
                return
            }
        }
        if !remember, !confirmed(.temporary, message: "Только до выхода? Потом потребуется новый одноразовый код.") { return }
        pendingEnrollment = request
        run("Подключение устройства…") { [self, store, remember] in
            if remember {
                do { try await Task.detached { try store.checkWritable() }.value }
                catch {
                    self.error = true
                    message = "Код не отправлен. Разблокируйте Связку ключей или выберите вход до выхода."
                    return
                }
            }
            let pairing: Pairing
            do { pairing = try await request.activate(perform: transport) }
            catch Problem.expiredInvitation {
                pendingEnrollment = nil
                throw Problem.expiredInvitation
            }
            // If the connection drops, preserve the device identity for an idempotent retry.
            pendingEnrollment = nil
            code = ""
            desk.configure(Relay(pairing: pairing, perform: transport))
            server = pairing.base.absoluteString
            switchTab(.local)
            if remember {
                do { try await Task.detached { try store.save(pairing) }.value }
                catch {
                    self.remember = false
                    switchTab(.settings)
                    self.error = true
                    message = "Ключ не записан. Сохраните его в настройках, иначе нужен новый код."
                    return
                }
            }
            status(remember ? "Устройство подключено. Ключ в Связке ключей." : "Подключено до выхода. Потом нужен новый код.")
        }
    }

    func rememberDevice() {
        guard !busy, !remember, let pairing = desk.pairing else { return }
        run("Сохранение ключа устройства…") { [self, store] in
            try await Task.detached { try store.save(pairing) }.value
            remember = true
            status("Ключ этого Mac сохранён в Связке ключей.")
        }
    }

    private func confirmed(_ request: Confirmation, message: String) -> Bool {
        guard confirm != request else { cancelConfirmation(); return true }
        cancelConfirmation()
        confirm = request
        status(message)
        confirmTimer = Task { [weak self] in
            try? await Task.sleep(nanoseconds: 8_000_000_000)
            guard !Task.isCancelled, self?.confirm == request else { return }
            self?.cancelConfirmation()
            self?.status("Подтверждение отменено.")
        }
        return false
    }

    func cancelConfirmation() {
        if confirm != nil { status("Подтверждение отменено.") }
        confirmTimer?.cancel()
        confirmTimer = nil
        confirm = nil
    }

    func forget() {
        guard !busy, !feed.working, tab == .settings, paired || keychainIssue,
              confirmed(.forget, message: "Подтвердите отключение. Записи на сервере останутся.") else { return }
        run("Отключение…") { [self, store] in
            if remember || keychainIssue { try await Task.detached { try store.forget() }.value }
            desk.configure(nil)
            server = ""
            keychainIssue = false
            switchTab(.settings)
            status("Подключение удалено с этого Mac.")
        }
    }

    func capture() {
        guard !paused, tab == .local, !busy else { return }
        query = ""
        localID = nil
        run("Чтение буфера Mac…") { [self] in
            localID = try await desk.capture()
            try await archive.persist(desk)
            status("В истории Mac. Отправка только вручную.")
        }
    }

    func select(_ id: String) {
        guard !busy, tab == .local, filtered.contains(where: { $0.id == id }) else { return }
        cancelConfirmation()
        localID = id
        status("Выбрана запись с Mac. Буфер не изменён.")
    }

    func move(_ step: Int) {
        guard !busy, tab != .settings else { return }
        let ids = tab == .local ? filtered.map(\.id) : desk.remote.map(\.id)
        guard !ids.isEmpty else { return }
        let current = ids.firstIndex { $0 == selectedID }
        let next = current.map { $0 + step } ?? (step > 0 ? 0 : ids.count - 1)
        guard ids.indices.contains(next) else { return }
        if tab == .local { select(ids[next]) } else { open(desk.remote[next]) }
    }

    @discardableResult
    func copy() -> Bool {
        guard !busy else { return false }
        cancelConfirmation()
        prune()
        guard let selected else { return false }
        do {
            try desk.copy(selected)
            status("В буфере Mac. Вставьте через ⌘V.")
            return true
        } catch { failure(error); return false }
    }

    func saveOnMac() {
        guard !busy, !paused, tab == .remote, let item = remoteItem, let clip = preview else { return }
        cancelConfirmation()
        do {
            localID = try desk.save(clip, from: item)
            switchTab(.local)
            localChange("Сохранено в истории Mac. Буфер не изменён.")
        } catch { failure(error) }
    }

    func send() {
        guard !busy, !paused, tab == .local else { return }
        prune()
        guard paired else { choose(.settings); return }
        guard let entry = localEntry, !entry.sent else { return }
        if Excerpt(entry.clip).needsReview,
           !confirmed(.send(entry.id), message: "Показан фрагмент. Отправить исходный текст целиком?") { return }
        run { [self] in
            try await desk.send(entry.id)
            status("Отправлено. На втором устройстве обновите список.")
        }
    }

    func refresh() {
        guard !paused, tab == .remote else { return }
        run { [self, presentation] in
            preview = nil
            remoteItem = nil
            try await desk.refresh()
            guard self.presentation == presentation else { status("Список обновлён."); return }
            if let first = desk.remote.first {
                try await inspect(first)
            } else { status("На сервере пока нет записей.") }
        }
    }

    func open(_ item: Metadata) {
        guard !paused, tab == .remote else { return }
        run { [self, presentation] in
            guard self.presentation == presentation else { status("Запрос отменён."); return }
            try await inspect(item)
        }
    }

    private func inspect(_ item: Metadata) async throws {
        preview = nil
        remoteItem = item
        let clip = try await desk.preview(item)
        if clip.kind == .png {
            try await Task.detached(priority: .userInitiated) {
                _ = try Bitmap.decode(clip.payload, format: .png)
            }.value
        }
        guard remoteItem == item else { status("Буфер не изменён."); return }
        preview = clip
        status("Расшифровано на Mac. Буфер не изменён.")
    }

    func remove() {
        guard !busy else { return }
        if tab == .local, let id = localID {
            cancelConfirmation()
            desk.remove(id)
            localID = nil
            localChange("Удалено только с Mac.")
        } else if !paused, tab == .remote, let item = remoteItem,
                  confirmed(.delete(item.id), message: "Удалить с сервера для всех устройств?") {
            run { [self] in
                try await desk.delete(item)
                remoteItem = nil
                preview = nil
                status("Удалено с сервера.")
            }
        }
    }

    func clear() {
        guard tab == .local, !busy, !desk.history.rows.isEmpty,
              confirmed(.clear, message: "Очистить всю историю Mac? Сервер и буфер не изменятся.") else { return }
        desk.clearLocal()
        localID = nil
        query = ""
        localChange("История Mac очищена. Сервер не изменён.")
    }
}
