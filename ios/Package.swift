// swift-tools-version: 5.9
import PackageDescription
let package = Package(name: "MarginCore", platforms: [.macOS(.v13), .iOS(.v17)], products: [.library(name: "MarginCore", targets: ["MarginCore"])], targets: [
    .target(name: "MarginCore", path: "Margin", exclude: ["Assets.xcassets", "BookTextView.swift", "Downloads.swift", "Info.plist", "LibraryStore.swift", "MarginApp.swift", "NarrationPlayer.swift", "Views.swift"], sources: ["Models.swift", "API.swift"]),
    .testTarget(name: "MarginCoreTests", dependencies: ["MarginCore"], path: "MarginTests")
])
