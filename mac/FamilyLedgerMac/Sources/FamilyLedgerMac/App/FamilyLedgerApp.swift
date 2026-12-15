import SwiftUI

@main
struct FamilyLedgerApp: App {
    @StateObject private var appState = AppState()

    var body: some Scene {
        WindowGroup("家庭账本") {
            RootView()
                .environmentObject(appState)
                .frame(minWidth: 900, minHeight: 620)
        }
        .defaultSize(width: 1080, height: 760)
        .windowResizability(.contentMinSize)
    }
}
