// swift-tools-version: 5.9
import PackageDescription

// The macOS application links only Apple system frameworks.
let package = Package(
    name: "BuferTURN",
    platforms: [.macOS(.v13)],
    products: [.executable(name: "BuferTURN", targets: ["BuferTURN"])],
    targets: [
        .executableTarget(name: "BuferTURN", dependencies: ["BuferCore"]),
        .target(name: "BuferCore"),
        .testTarget(name: "BuferCoreTests", dependencies: ["BuferCore"]),
        .testTarget(name: "BuferMacTests", dependencies: ["BuferTURN", "BuferCore"]),
    ]
)
