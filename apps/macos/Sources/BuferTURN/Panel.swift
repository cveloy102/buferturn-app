import AppKit
import BuferCore
import SwiftUI

@MainActor
struct Panel: View {
    static let size = CGSize(width: 414, height: 548)
    @ObservedObject var model: PanelModel
    let close: () -> Void
    private var settings: Bool { model.tab == .settings || !model.paired }

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            Header(model: model, feed: model.feed, close: close)
            if settings {
                SettingsView(model: model)
            } else {
                FeedView(feed: model.feed)
            }
        }
        .font(Brand.body())
        .foregroundStyle(Brand.ink)
        .padding(.horizontal, 18)
        .padding(.top, 16)
        .padding(.bottom, 14)
        .frame(width: Self.size.width, height: Self.size.height, alignment: .topLeading)
        .background(Brand.back)
        .tint(Brand.red)
        .environment(\.colorScheme, .dark)
    }
}

@MainActor
private struct Header: View {
    @ObservedObject var model: PanelModel
    @ObservedObject var feed: SharedFeed
    let close: () -> Void
    private var state: (String,Color) {
        guard model.paired else { return ("Не подключён", Brand.muted) }
        if model.tab == .settings { return ("Привязан", Brand.mint) }
        switch feed.state {
        case .online: return ("В сети", Brand.mint)
        case .offline: return ("Нет связи", Brand.warning)
        case .checking: return ("Проверка", Brand.muted)
        }
    }

    var body: some View {
        HStack(alignment: .center, spacing: 5) {
            VStack(alignment: .leading, spacing: 3) {
                Text("[ БУФЕР ОБМЕНА / macOS ]")
                    .font(Brand.mono(10)).tracking(0.6).foregroundStyle(Brand.coral)
                HStack(spacing: 0) {
                    Text("BuferTURN").tracking(-0.15)
                    Text("_").foregroundStyle(Brand.red)
                }
                .font(Brand.wordmark)
                .accessibilityElement(children: .ignore)
                .accessibilityLabel("BuferTURN")
            }
            Spacer(minLength: 2)
            HStack(spacing: 6) {
                Circle().fill(state.1).frame(width: 6, height: 6).accessibilityHidden(true)
                Text(state.0).font(Brand.mono(10)).foregroundStyle(state.1)
            }
            .fixedSize()
            if model.paired {
                let back = model.tab == .settings
                ToolButton(symbol: back ? "chevron.backward" : "gearshape",
                           label: back ? "Назад в ленту" : "Настройки (⌘,)", size: 31) {
                    model.choose(back ? .local : .settings)
                }
                .disabled(model.busy || feed.working)
            }
            ToolButton(symbol: "xmark", label: "Закрыть панель (Esc)", size: 28, action: close)
        }
    }
}

@MainActor
private struct SettingsView: View {
    @ObservedObject var model: PanelModel

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            if model.paired { connection }
            else if model.keychainIssue { keychain }
            else { setup }
            if model.busy || model.error || model.confirm != nil {
                Text(model.message)
                    .font(Brand.body(12))
                    .foregroundStyle(model.error ? Brand.warning : Brand.muted)
                    .fixedSize(horizontal: false, vertical: true)
                    .accessibilityLabel(model.message)
            }
            Spacer(minLength: 1)
            HStack {
                Text(verbatim: MacBuild.versionFootnote)
                    .font(Brand.mono(10)).foregroundStyle(Brand.muted)
                Spacer()
                Button("Выйти из BuferTURN") { NSApp.terminate(nil) }
                    .buttonStyle(.plain)
                    .font(Brand.body(11)).foregroundStyle(Brand.muted)
                    .disabled(model.busy || model.feed.working)
                    .help("Завершить приложение (⌘Q)")
            }
        }
    }

    @ViewBuilder private var setup: some View {
        VStack(alignment: .leading, spacing: 5) {
            Text("Подключить этот Mac").font(Brand.body(19).weight(.bold))
            Text("Введите адрес сервера и одноразовый код для этого устройства.")
                .font(Brand.body(13)).foregroundStyle(Brand.muted)
                .fixedSize(horizontal: false, vertical: true)
        }
        VStack(alignment: .leading, spacing: 6) {
            Text("СЕРВЕР").font(Brand.mono(10)).foregroundStyle(Brand.muted)
            TextField("https://", text: $model.server)
                .macInput().accessibilityLabel("HTTPS-адрес сервера")
                .disabled(model.busy || model.retrying)
        }
        VStack(alignment: .leading, spacing: 6) {
            HStack {
                Text("КОД ПРИВЯЗКИ").font(Brand.mono(10)).foregroundStyle(Brand.muted)
            }
            SecureField(model.retrying ? "Код сохранён для повтора" : "ct2.…", text: $model.code)
                .macInput().accessibilityLabel("Одноразовый код ct2")
                .disabled(model.busy || model.retrying)
                .onSubmit { if model.canConnect { model.connect() } }
        }
        Toggle("Запомнить в Связке ключей", isOn: $model.remember)
            .toggleStyle(.checkbox)
            .disabled(model.busy)
            .onChange(of: model.remember) { _ in model.cancelConfirmation() }
        HStack(spacing: 8) {
            if model.hasEnrollmentDraft {
                Button("Отмена") { model.cancelEnrollment() }
                    .buttonStyle(ActionStyle())
                    .disabled(model.busy)
                    .help("Очистить адрес и код")
            }
            Button(action: model.connect) {
                Text(model.confirm == .temporary ? "Подключить до выхода" :
                        (model.retrying ? "Повторить подключение" : "Подключить устройство"))
                    .frame(maxWidth: .infinity)
            }
            .buttonStyle(ActionStyle(primary: true))
            .disabled(!model.canConnect)
        }
        if !model.error && model.confirm == nil && !model.busy {
            Label("Буфер читается только при вставке.", systemImage: "lock")
                .font(Brand.body(12)).foregroundStyle(Brand.muted)
                .fixedSize(horizontal: false, vertical: true)
        }
    }

    @ViewBuilder private var connection: some View {
        Text("Настройки").font(Brand.body(19).weight(.bold))
        VStack(alignment: .leading, spacing: 8) {
            Text("ЭТОТ MAC").font(Brand.mono(10)).foregroundStyle(Brand.coral)
            Text(verbatim: model.desk.pairing?.base.host ?? "")
                .lineLimit(1).truncationMode(.middle)
            Text("ID устройства: " + (model.desk.pairing?.fingerprint ?? ""))
                .font(Brand.mono()).foregroundStyle(Brand.muted)
            if !model.remember {
                Button("Сохранить в Связке ключей", action: model.rememberDevice)
                    .buttonStyle(ActionStyle(compact: true)).disabled(model.busy)
            }
        }.macCard()
        if model.loginState != .unavailable {
            Toggle("Запускать при входе на Mac", isOn: Binding(
                get: { model.loginRequested }, set: { value in model.setLogin(value) }))
                .toggleStyle(.switch).disabled(model.busy)
            if model.loginState == .approval {
                Button("Открыть настройки входа", action: model.openLoginSettings)
                    .buttonStyle(ActionStyle(compact: true))
            }
        }
        HStack {
            Button(action: model.forget) {
                Text(model.confirm == .forget ? "Да, отключить" : "Отключить этот Mac")
                    .foregroundStyle(Brand.warning)
            }.buttonStyle(ActionStyle()).disabled(model.busy)
            if model.confirm == .forget {
                Button("Отмена", action: model.cancelConfirmation).buttonStyle(ActionStyle())
            }
        }
        if !model.error && model.confirm == nil && !model.busy {
            Text("Отключение на этом Mac не удаляет записи с сервера.")
                .font(Brand.body(12)).foregroundStyle(Brand.muted)
                .fixedSize(horizontal: false, vertical: true)
        }
    }

    @ViewBuilder private var keychain: some View {
        Text("Связка ключей недоступна").font(Brand.body(18).weight(.bold))
        Text("Разблокируйте её на Mac и повторите проверку. Новый код пока не нужен.")
            .font(Brand.body(13)).foregroundStyle(Brand.muted)
        Button("Проверить ещё раз", action: model.restore)
            .buttonStyle(ActionStyle()).disabled(model.busy)
    }
}
