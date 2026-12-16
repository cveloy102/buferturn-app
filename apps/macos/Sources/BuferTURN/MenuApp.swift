import AppKit
import SwiftUI

@main
@MainActor
final class MenuApp: NSObject, NSApplicationDelegate, NSPopoverDelegate {
    private var item: NSStatusItem!
    private let popup = NSPopover()
    private lazy var model = PanelModel()
    private var timer: Timer?
    private var keys: Any?

    static func main() {
        let app = NSApplication.shared
        let delegate = MenuApp()
        app.setActivationPolicy(.accessory)
        app.delegate = delegate
        withExtendedLifetime(delegate) { app.run() }
    }

    func applicationDidFinishLaunching(_ notification: Notification) {
        // Accessory applications have no storyboard-provided Edit menu. Forward standard
        // shortcuts to the focused text field so a long pairing code can be pasted.
        let menu = NSMenu()
        let edit = NSMenu(title: "Правка")
        edit.addItem(withTitle: "Вырезать", action: #selector(NSText.cut(_:)), keyEquivalent: "x")
        edit.addItem(withTitle: "Копировать", action: #selector(NSText.copy(_:)), keyEquivalent: "c")
        edit.addItem(withTitle: "Вставить", action: #selector(NSText.paste(_:)), keyEquivalent: "v")
        edit.addItem(withTitle: "Выбрать всё", action: #selector(NSText.selectAll(_:)), keyEquivalent: "a")
        let parent = NSMenuItem()
        menu.addItem(parent)
        parent.submenu = edit
        NSApp.mainMenu = menu

        item = NSStatusBar.system.statusItem(withLength: NSStatusItem.squareLength)
        let title = "BuferTURN · общая лента"
        item.button?.image = NSImage(systemSymbolName: "doc.on.doc", accessibilityDescription: title)?
            .withSymbolConfiguration(.init(pointSize: 15, weight: .semibold))
        item.button?.image?.isTemplate = true
        item.button?.toolTip = title
        item.button?.setAccessibilityLabel(title)
        item.button?.target = self
        item.button?.action = #selector(toggle)
        popup.behavior = .transient
        popup.delegate = self
        let closePanel = { [weak self] in
            self?.popup.performClose(nil)
            NSApp.hide(nil)
        }
        let panel = Panel(model: model, close: closePanel)
        popup.contentViewController = NSHostingController(rootView: panel)
        popup.contentSize = Panel.size
        keys = NSEvent.addLocalMonitorForEvents(matching: .keyDown) { [weak self] event in
            guard let self, self.popup.isShown, self.popup.contentViewController?.view.window?.isKeyWindow == true
            else { return event }
            let editing = self.popup.contentViewController?.view.window?.firstResponder is NSTextView
            return PanelKeys.handle(event, model: self.model, editing: editing,
                                    close: { self.popup.performClose(nil) },
                                    quit: { NSApp.terminate(nil) }) ? nil : event
        }
        // Show onboarding on a user's first launch. Subsequent login-item starts
        // stay in the menu bar, and a Finder reopen always reveals the popover.
        let first = !UserDefaults.standard.bool(forKey: MacBuild.firstLaunchKey)
        let shouldShow = first
        if shouldShow {
            DispatchQueue.main.async { [weak self] in self?.showIfNeeded() }
        }
        timer = Timer.scheduledTimer(withTimeInterval: 60, repeats: true) { [weak self] _ in
            Task { @MainActor in self?.model.prune(flush: true) }
        }
    }

    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool {
        showIfNeeded()
        return true
    }

    private func showIfNeeded() {
        guard !popup.isShown else { return }
        toggle()
    }

    @objc private func toggle() {
        guard let button = item.button else { return }
        if popup.isShown { popup.performClose(nil); return }
        model.show()
        NSApp.activate(ignoringOtherApps: true)
        popup.show(relativeTo: button.bounds, of: button, preferredEdge: .minY)
        popup.contentViewController?.view.window?.makeKey()
        if popup.isShown { UserDefaults.standard.set(true, forKey: MacBuild.firstLaunchKey) }
    }


    func popoverDidClose(_ notification: Notification) { model.hide() }
}

@MainActor
enum PanelKeys {
    // Only while the popover itself owns focus, never globally. Leave text
    // editors alone so pasting ct2 in Settings cannot upload it to the feed.
    static func handle(_ event: NSEvent, model: PanelModel, editing: Bool,
                       close: () -> Void, quit: () -> Void,
                       open: (URL) -> Bool = { AppLinkOpener.open($0) }) -> Bool {
        let flags = event.modifierFlags.intersection([.command, .option, .control, .shift])
        let feed = model.feed
        if flags.isEmpty && event.keyCode == 53 {
            if feed.chooseLinkID != nil { feed.chooseLinkID = nil }
            else if feed.deleteID != nil { feed.deleteID = nil }
            else if model.confirm != nil { model.cancelConfirmation() }
            else if model.tab == .settings && model.paired { model.choose(.local) }
            else { close() }
            return true
        }
        if flags == .command && event.keyCode == 12 {
            if !model.busy, !feed.working { quit() }
            return true
        }
        guard model.paired, model.tab != .settings, feed.visible,
              feed.deleteID == nil, feed.chooseLinkID == nil,
              !editing
        else { return false }
        if flags == .command {
            switch event.keyCode {
            case 8: if let row = feed.selected, !event.isARepeat { feed.copy(row) }
            case 9: if !event.isARepeat { feed.paste() }
            case 31: if let row = feed.selected, !event.isARepeat { feed.open(row, using: open) }
            case 43: model.choose(.settings)
            default: return false
            }
            return true
        }
        guard flags.isEmpty else { return false }
        switch event.keyCode {
        case 125: feed.move(1)
        case 126: feed.move(-1)
        case 36, 76: if let row = feed.selected, !event.isARepeat { feed.copy(row) }
        default: return false
        }
        return true
    }
}
