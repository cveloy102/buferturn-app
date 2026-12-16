import AppKit
import CoreGraphics
import Darwin
import Foundation
import MachO

func fail(_ message: String, status: Int32 = 1) -> Never {
    FileHandle.standardError.write(Data((message + "\n").utf8))
    exit(status)
}

let hasAqua = CGSessionCopyCurrentDictionary() != nil && CGMainDisplayID() != kCGNullDirectDisplay
if CommandLine.arguments == [CommandLine.arguments[0], "--probe-aqua"] {
    print(hasAqua ? "AQUA=available" : "AQUA=unavailable")
    exit(hasAqua ? 0 : 77)
}

guard CommandLine.arguments.count == 3 else { fail("Supply one copied .app and a CPU architecture.") }
let bundle = URL(fileURLWithPath: CommandLine.arguments[1]).standardizedFileURL.resolvingSymlinksInPath()
let arch = CommandLine.arguments[2]
let cpu: Int
switch arch {
case "arm64": cpu = Int(CPU_TYPE_ARM64)
case "x86_64": cpu = Int(CPU_TYPE_X86_64)
default: fail("Unexpected CPU architecture.")
}
guard hasAqua else { fail("No Aqua display session; application launch not tested.", status: 77) }
let key = "io.github.cveloy102.buferturn.macos"
guard bundle.pathExtension == "app", Bundle(url: bundle)?.bundleIdentifier == key else {
    fail("Not the expected release application.")
}
func exactApps() -> [NSRunningApplication] {
    NSRunningApplication.runningApplications(withBundleIdentifier: key).filter {
        $0.bundleURL?.resolvingSymlinksInPath().path == bundle.path
    }
}
guard exactApps().isEmpty else { fail("The test copy is already running. Don't touch an existing instance.") }
let launcher = Process()
launcher.executableURL = URL(fileURLWithPath: "/usr/bin/open")
// Use the ephemeral argument domain only, not a preference write. This
// opens the status-bar application without opening the enrollment popup.
launcher.arguments = ["-n", "-g", bundle.path, "--args", "-BuferTURN.HasShownPanel", "YES"]
do { try launcher.run() } catch { fail("LaunchServices could not be invoked.") }
launcher.waitUntilExit()
guard launcher.terminationStatus == 0 else { fail("LaunchServices could not open the copied application.") }
let deadline = Date().addingTimeInterval(20)
while Date() < deadline {
    RunLoop.current.run(until: Date().addingTimeInterval(0.10))
    if let app = exactApps().first, app.isFinishedLaunching {
        let correct = app.executableArchitecture == cpu && app.activationPolicy == .accessory
        _ = app.terminate()
        guard correct else { fail("Copied application did not start as the expected native accessory process.") }
        print("PASS launched copied .app via LaunchServices as native \(arch) accessory process.")
        exit(0)
    }
}
for app in exactApps() { _ = app.terminate() }
fail("Copied application did not finish launching within 20 seconds.")
