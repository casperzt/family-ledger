// swift-tools-version: 5.9
import PackageDescription

let package = Package(
    name: "FamilyLedgerMac",
    platforms: [
        .macOS(.v14)
    ],
    products: [
        .executable(name: "FamilyLedgerMac", targets: ["FamilyLedgerMac"])
    ],
    targets: [
        .executableTarget(
            name: "FamilyLedgerMac",
            path: "Sources/FamilyLedgerMac",
            linkerSettings: [
                .linkedFramework("Security")
            ]
        )
    ]
)
