import SwiftUI
import BuferCore

@MainActor
struct FeedView: View {
    @ObservedObject var feed: SharedFeed

    var body: some View {
        VStack(spacing: 10) {
            HStack(spacing: 8) {
                if feed.retry {
                    Button("Сбросить", action: feed.discardRetry)
                        .buttonStyle(ActionStyle()).disabled(feed.working)
                        .help("Забыть повтор, не удаляя записи из общей ленты")
                }
                Button { feed.paste(retrying: feed.retry) } label: {
                    HStack(spacing: 9) {
                        Image(systemName: feed.retry ? "arrow.clockwise" : "doc.on.clipboard")
                            .font(.system(size: 14, weight: .semibold))
                        Text(feed.working ? "Подождите…" :
                                (feed.retry ? "Повторить отправку" : "Вставить из буфера"))
                        if !feed.retry {
                            Spacer()
                            Text("⌘V").font(.system(size: 13, weight: .semibold))
                        }
                    }
                    .frame(maxWidth: .infinity)
                }
                .buttonStyle(ActionStyle(primary: true))
                .disabled(feed.working)
                .help(feed.retry ? "Повтор того же зашифрованного пакета без повторного чтения" :
                        "Отправить текст или изображение с этого Mac в общую ленту")
            }
            if let id = feed.chooseLinkID, let row = feed.rows.first(where: { $0.id == id }) {
                links(row)
            } else if feed.rows.isEmpty {
                empty
            } else {
                timeline
            }
            footer.frame(maxWidth: .infinity, minHeight: 28, alignment: .leading)
        }
    }

    private var empty: some View {
        let waiting = feed.state == .checking || feed.loading
        let offline = feed.state == .offline
        return VStack(spacing: 12) {
            Image(systemName: waiting ? "arrow.triangle.2.circlepath" : (offline ? "wifi.slash" : "doc.on.doc"))
                .font(.system(size: 29, weight: .medium))
                .foregroundStyle(Brand.coral)
                .frame(width: 62, height: 62)
                .background(Brand.card, in: RoundedRectangle(cornerRadius: 16, style: .continuous))
            Text(waiting ? "Открываем ленту…" : (offline ? "Сервер недоступен" :
                    (feed.invalidCount > 0 ? "Не удалось открыть записи" : "Общая лента пока пуста")))
                .font(Brand.body(16).weight(.bold))
            Text(waiting ? "Расшифровка на этом Mac" :
                    (offline ? "Повторим подключение автоматически." :
                        (feed.invalidCount > 0 ? "Проверьте код группы." :
                           "Скопируйте текст или картинку\nи нажмите ⌘V в этом окне.")))
                .font(Brand.body(13)).foregroundStyle(Brand.muted).multilineTextAlignment(.center)
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
    }

    private var timeline: some View {
        ScrollViewReader { proxy in
            ScrollView {
                LazyVStack(spacing: 6) {
                    ForEach(feed.rows) { row in
                        ClipRow(row: row, selected: feed.selectedID == row.id,
                                actionsLocked: feed.working, feed: feed).equatable().id(row.id)
                    }
                }
                .padding(.vertical, 1)
                .padding(.trailing, 2)
            }
            .onChange(of: feed.selectedID) { id in
                if let id { proxy.scrollTo(id) }
            }
        }
    }

    private func links(_ row: FeedRow) -> some View {
        VStack(alignment: .leading, spacing: 9) {
            HStack {
                Text("Какую ссылку открыть?").font(Brand.body(15).weight(.bold))
                Spacer()
                ToolButton(symbol: "xmark", label: "Отмена") { feed.chooseLinkID = nil }
            }
            ScrollView {
                LazyVStack(spacing: 6) {
                    ForEach(Array(row.links.enumerated()), id: \.offset) { index, link in
                        Button { feed.open(row, at: index) } label: {
                            VStack(alignment: .leading, spacing: 4) {
                                Text(verbatim: link.host ?? "").foregroundStyle(Brand.ink).lineLimit(1)
                                Text(verbatim: link.absoluteString).foregroundStyle(Brand.muted).lineLimit(2)
                            }.frame(maxWidth: .infinity, alignment: .leading).padding(.vertical, 5)
                        }
                        .buttonStyle(ActionStyle())
                        .help(link.absoluteString)
                    }
                }
            }
        }
    }

    @ViewBuilder private var footer: some View {
        if feed.deleteID != nil {
            HStack(spacing: 8) {
                VStack(alignment: .leading, spacing: 4) {
                    Text("Удалить у всех?").font(Brand.body(12))
                    if feed.deletingRevealsDuplicate {
                        Text("Удалится последняя копия. Предыдущая снова появится в ленте.")
                            .font(Brand.body(10)).foregroundStyle(Brand.muted)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                }
                Spacer()
                Button("Отмена") { feed.deleteID = nil }.buttonStyle(ActionStyle(compact: true))
                Button(action: feed.removeConfirmed) {
                    Text("Удалить").foregroundStyle(Brand.warning)
                }.buttonStyle(ActionStyle(compact: true))
            }
        } else if let notice = feed.notice {
            Text(notice.text)
                .font(Brand.body(12)).lineLimit(2)
                .foregroundStyle(notice.error ? Brand.warning : Brand.mint)
        } else if feed.invalidCount > 0 {
            Text("Некоторые записи недоступны").font(Brand.body(12)).foregroundStyle(Brand.warning)
        } else if feed.rows.isEmpty {
            Text("⌘, · настройки")
                .font(Brand.mono(10)).foregroundStyle(Brand.muted)
        } else {
            HStack(spacing: 0) {
                Text("Клик или ⌘C · копировать")
                Spacer()
                if feed.selected?.links.isEmpty == false { Text("⌘O · открыть") }
                else { Text("↑ ↓ · выбор") }
            }
            .font(Brand.mono(10)).foregroundStyle(Brand.muted)
        }
    }
}

@MainActor
private struct ClipRow: View, Equatable {
    let row: FeedRow
    let selected: Bool
    let actionsLocked: Bool
    let feed: SharedFeed
    @State private var hovered = false

    // A clipboard notice, poll indicator or unrelated selection should not
    // rebuild every visible image/button/menu. Only the affected row changes.
    nonisolated static func == (lhs: ClipRow, rhs: ClipRow) -> Bool {
        lhs.row.item == rhs.row.item && lhs.selected == rhs.selected &&
        lhs.actionsLocked == rhs.actionsLocked
    }
    private var title: String { row.clip.kind == .png ? "PNG" : (row.links.isEmpty ? "Текст" : "Ссылка") }
    private var accessibility: String {
        row.clip.kind == .png ? "Скопировать изображение: \(row.title)" : "Скопировать: \(row.title)"
    }

    var body: some View {
        HStack(spacing: 0) {
            Button { feed.copy(row) } label: {
                HStack(spacing: 10) {
                    tile
                    VStack(alignment: .leading, spacing: 4) {
                        Text(verbatim: row.title).lineLimit(2).multilineTextAlignment(.leading)
                            .font(Brand.body(13)).foregroundStyle(Brand.ink)
                        Text(row.item.date, format: .dateTime.day().month(.abbreviated).hour().minute())
                            .font(Brand.mono(10)).foregroundStyle(Brand.muted)
                    }
                    .frame(maxWidth: .infinity, alignment: .leading)
                }
                .padding(.vertical, 9)
                .padding(.leading, 9)
                .frame(minHeight: 59)
                .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .help("Скопировать")
            .accessibilityLabel(accessibility)
            if !row.links.isEmpty {
                ToolButton(symbol: "arrow.up.right", label: "Открыть ссылку (⌘O)", accent: true) {
                    feed.open(row)
                }
            } else if row.clip.kind == .png {
                ToolButton(symbol: "square.and.arrow.down", label: "Сохранить PNG…") {
                    feed.savePNG(row)
                }
            }
            Menu {
                Button("Скопировать") { feed.copy(row) }
                if !row.links.isEmpty { Button("Открыть ссылку") { feed.open(row) } }
                if row.clip.kind == .png { Button("Сохранить PNG…") { feed.savePNG(row) } }
                Divider()
                Button("Удалить у всех…", role: .destructive) { feed.requestDelete(row) }
                    .disabled(actionsLocked)
            } label: {
                Image(systemName: "ellipsis").foregroundStyle(Brand.muted)
                    .font(.system(size: 14, weight: .semibold))
                    .frame(width: 26, height: 30)
                    .contentShape(Rectangle())
            }
            .menuStyle(.borderlessButton)
            .menuIndicator(.hidden)
            .frame(width: 29)
            .fixedSize()
            .padding(.trailing, 6)
            .accessibilityLabel("Действия: " + title)
        }
        .background(selected ? Brand.selected : (hovered ? Brand.rgb(0x211F1F) : Brand.card))
        .clipShape(RoundedRectangle(cornerRadius: 10, style: .continuous))
        .overlay(RoundedRectangle(cornerRadius: 10, style: .continuous)
            .strokeBorder(selected ? Brand.red : (hovered ? Brand.rgb(0x615D58) : Brand.line), lineWidth: 1)
            .allowsHitTesting(false))
        .onHover { hovered = $0 }
    }

    @ViewBuilder private var tile: some View {
        ZStack {
            Brand.back
            if let picture = row.thumbnail {
                Image(decorative: picture, scale: 1).resizable().scaledToFill()
            } else if !row.links.isEmpty {
                Image(systemName: "link").font(.system(size: 16, weight: .semibold))
                    .foregroundStyle(Brand.coral)
            } else {
                Text("Aa").font(Brand.body(15).weight(.bold)).foregroundStyle(Brand.muted)
            }
        }
        .frame(width: 39, height: 39)
        .clipShape(RoundedRectangle(cornerRadius: 7, style: .continuous))
        .accessibilityHidden(true)
    }
}
