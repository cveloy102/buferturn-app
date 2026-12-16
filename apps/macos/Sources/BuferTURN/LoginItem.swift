import BuferCore
import Foundation
import ServiceManagement

enum LoginState { case disabled, enabled, approval, unavailable }

/// No registration happens on launch, installation or update. Only a user toggle
/// invokes ServiceManagement, and tests inject a fake instead of touching login items.
@MainActor
protocol LoginControl {
    var state: LoginState { get }
    func setEnabled(_ value: Bool) throws
    func openSettings()
}

@MainActor
struct MacLoginItem: LoginControl {
    private var isPackaged: Bool {
        guard Bundle.main.bundleIdentifier != nil,
              Bundle.main.bundleURL.pathExtension.lowercased() == "app",
              let executable = Bundle.main.executableURL, executable.isFileURL else { return false }
        return FileManager.default.isExecutableFile(atPath: executable.path)
    }

    var state: LoginState {
        Self.presentation(SMAppService.mainApp.status, packaged: isPackaged)
    }

    static func presentation(_ status: SMAppService.Status, packaged: Bool) -> LoginState {
        guard packaged else { return .unavailable }
        switch status {
        case .enabled: return .enabled
        case .notRegistered: return .disabled
        case .requiresApproval: return .approval
        // For this app's main executable, a fresh package can still ask
        // ServiceManagement to register it explicitly. An absent service
        // reports off, never "enabled", and does not register on read.
        case .notFound: return .disabled
        @unknown default: return .unavailable
        }
    }

    func setEnabled(_ value: Bool) throws {
        guard isPackaged else { throw Problem.loginItem }
        if value { try SMAppService.mainApp.register() }
        else { try SMAppService.mainApp.unregister() }
    }

    func openSettings() { SMAppService.openSystemSettingsLoginItems() }
}
