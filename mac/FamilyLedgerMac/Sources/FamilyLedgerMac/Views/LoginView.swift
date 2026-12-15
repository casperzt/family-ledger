import AppKit
import SwiftUI

struct LoginView: View {
    @EnvironmentObject private var appState: AppState
    @State private var password = ""
    @FocusState private var focusedField: Field?

    private enum Field: Hashable {
        case server
        case username
        case password
    }

    var body: some View {
        ZStack {
            LinearGradient(
                colors: [
                    Color.accentColor.opacity(0.16),
                    Color(nsColor: .windowBackgroundColor)
                ],
                startPoint: .topLeading,
                endPoint: .bottomTrailing
            )
            .ignoresSafeArea()

            VStack(spacing: 22) {
                VStack(spacing: 8) {
                    Image(systemName: "book.closed.fill")
                        .font(.system(size: 42))
                        .foregroundStyle(.tint)
                    Text("家庭账本")
                        .font(.largeTitle.bold())
                    Text("登录后查看你的账本")
                        .foregroundStyle(.secondary)
                }

                VStack(spacing: 14) {
                    fieldRow("服务器") {
                        TextField("http://192.168.1.100:8000", text: $appState.serverAddress)
                            .textFieldStyle(.roundedBorder)
                            .focused($focusedField, equals: .server)
                            .onSubmit { focusedField = .username }
                    }

                    fieldRow("用户名") {
                        TextField("用户名", text: $appState.loginUsername)
                            .textFieldStyle(.roundedBorder)
                            .focused($focusedField, equals: .username)
                            .onSubmit { focusedField = .password }
                    }

                    fieldRow("密码") {
                        SecureField("密码", text: $password)
                            .textFieldStyle(.roundedBorder)
                            .focused($focusedField, equals: .password)
                            .onSubmit { submit() }
                    }

                    if let error = appState.loginError {
                        Label(error, systemImage: "exclamationmark.triangle.fill")
                            .font(.callout)
                            .foregroundStyle(.red)
                            .fixedSize(horizontal: false, vertical: true)
                            .frame(maxWidth: .infinity, alignment: .leading)
                    }

                    Button(action: submit) {
                        HStack(spacing: 8) {
                            if appState.isLoggingIn {
                                ProgressView()
                                    .controlSize(.small)
                            }
                            Text(appState.isLoggingIn ? "登录中…" : "登录")
                                .frame(maxWidth: .infinity)
                        }
                    }
                    .buttonStyle(.borderedProminent)
                    .controlSize(.large)
                    .disabled(appState.isLoggingIn || password.isEmpty)
                }
                .padding(24)
                .frame(width: 390)
                .background(.regularMaterial, in: RoundedRectangle(cornerRadius: 18))
                .overlay(
                    RoundedRectangle(cornerRadius: 18)
                        .strokeBorder(Color.primary.opacity(0.08))
                )

                Text("登录凭证保存在本机偏好设置中")
                    .font(.caption)
                    .foregroundStyle(.secondary)
            }
            .padding(40)
        }
        .onAppear {
            if appState.loginUsername.isEmpty {
                focusedField = .server
            } else {
                focusedField = .password
            }
        }
    }

    private func fieldRow<Content: View>(_ title: String,
                                         @ViewBuilder content: () -> Content) -> some View {
        HStack(spacing: 12) {
            Text(title)
                .foregroundStyle(.secondary)
                .frame(width: 54, alignment: .leading)
            content()
        }
    }

    private func submit() {
        guard !appState.isLoggingIn else { return }
        Task {
            let success = await appState.login(password: password)
            if success {
                password = ""
            }
        }
    }
}
