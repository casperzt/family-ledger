import SwiftUI

struct SettingsView: View {
    @EnvironmentObject private var appState: AppState
    @Environment(\.dismiss) private var dismiss

    @State private var address = ""
    @State private var errorMessage: String?
    @State private var isSaving = false

    var body: some View {
        VStack(alignment: .leading, spacing: 18) {
            HStack {
                Text("设置")
                    .font(.title2.bold())
                Spacer()
                Button("完成") {
                    dismiss()
                }
            }

            Divider()

            VStack(alignment: .leading, spacing: 8) {
                Text("服务器地址")
                    .font(.headline)
                TextField("http://192.168.1.100:8000", text: $address)
                    .textFieldStyle(.roundedBorder)
                HStack {
                    Text("修改地址后需要重新登录。")
                        .font(.caption)
                        .foregroundStyle(.secondary)
                    Spacer()
                    Button("恢复默认") {
                        address = AppState.defaultServer
                    }
                    .buttonStyle(.link)
                }
            }

            if let name = appState.displayName, !name.isEmpty {
                VStack(alignment: .leading, spacing: 3) {
                    Text("当前用户")
                        .font(.headline)
                    Text(name)
                        .foregroundStyle(.secondary)
                }
            }

            if let errorMessage {
                InlineErrorBanner(message: errorMessage)
            }

            Spacer(minLength: 0)

            HStack {
                Button("退出登录", role: .destructive) {
                    Task {
                        await appState.logout()
                        dismiss()
                    }
                }
                .disabled(isSaving)

                Spacer()

                if isSaving {
                    ProgressView()
                        .controlSize(.small)
                }

                Button("保存") {
                    Task { await save() }
                }
                .buttonStyle(.borderedProminent)
                .disabled(isSaving)
            }
        }
        .padding(24)
        .frame(width: 480)
        .frame(minHeight: 340)
        .onAppear {
            address = appState.serverAddress
        }
    }

    private func save() async {
        guard !isSaving else { return }
        isSaving = true
        errorMessage = nil
        defer { isSaving = false }

        if let error = await appState.saveServerAddress(address) {
            errorMessage = error
        } else {
            dismiss()
        }
    }
}
