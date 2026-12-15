import SwiftUI

struct RootView: View {
    @EnvironmentObject private var appState: AppState

    var body: some View {
        Group {
            switch appState.phase {
            case .launching:
                LaunchView()
            case .loggedOut:
                LoginView()
            case .loggedIn:
                WebAppView()
            }
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .task {
            await appState.start()
        }
    }
}

private struct LaunchView: View {
    var body: some View {
        VStack(spacing: 16) {
            Image(systemName: "book.closed.fill")
                .font(.system(size: 42))
                .foregroundStyle(.tint)
            Text("家庭账本")
                .font(.title2.bold())
            ProgressView()
                .controlSize(.small)
            Text("正在恢复登录状态…")
                .font(.callout)
                .foregroundStyle(.secondary)
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
    }
}
