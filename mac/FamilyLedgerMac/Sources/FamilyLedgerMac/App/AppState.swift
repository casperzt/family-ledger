import Combine
import Foundation

@MainActor
final class AppState: ObservableObject {
    enum Phase: Equatable {
        case launching
        case loggedOut
        case loggedIn
    }

    static let defaultServer = "http://192.168.1.100:8000"

    @Published private(set) var phase: Phase = .launching
    @Published var serverAddress: String
    @Published var loginUsername: String
    @Published private(set) var displayName: String?
    @Published var loginError: String?
    @Published private(set) var isLoggingIn = false
    @Published var dataRevision = 0

    private var token: String?
    private var api: APIClient?
    private var bootstrapCache: Bootstrap?
    private var hasStarted = false

    /// 供内嵌网页界面使用：macOS Bearer Token 同时也是有效的 ledger_session Cookie。
    var authToken: String? { token }

    private enum DefaultsKey {
        static let server = "familyledger.server"
        static let username = "familyledger.username"
    }

    init() {
        let defaults = UserDefaults.standard
        serverAddress = defaults.string(forKey: DefaultsKey.server) ?? Self.defaultServer
        loginUsername = defaults.string(forKey: DefaultsKey.username) ?? ""

        token = KeychainStore.loadToken()
        if let token,
           let root = APIClient.normalizeServer(serverAddress) {
            api = APIClient(baseURL: root.appendingPathComponent("api"), token: token)
        }
    }

    // MARK: - 启动

    func start() async {
        guard !hasStarted else { return }
        hasStarted = true

        guard self.token != nil else {
            phase = .loggedOut
            return
        }
        guard let api else {
            self.token = nil
            KeychainStore.deleteToken()
            loginError = "服务器地址无效，请重新输入后再登录"
            phase = .loggedOut
            return
        }

        do {
            let bootstrap: Bootstrap = try await api.get("bootstrap")
            bootstrapCache = bootstrap
            displayName = bootstrap.user
            phase = .loggedIn
        } catch let error as APIError {
            if error.isUnauthorized {
                clearSession()
                loginError = "登录已过期，请重新登录"
            } else {
                loginError = "无法连接服务器：\(error.localizedDescription)"
            }
            phase = .loggedOut
        } catch is CancellationError {
            phase = .loggedOut
        } catch {
            loginError = "启动失败：\(error.localizedDescription)"
            phase = .loggedOut
        }
    }

    // MARK: - 登录 / 退出

    @discardableResult
    func login(password: String) async -> Bool {
        guard !isLoggingIn else { return false }
        isLoggingIn = true
        loginError = nil
        defer { isLoggingIn = false }

        let username = loginUsername.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !username.isEmpty else {
            loginError = "请输入用户名"
            return false
        }
        guard !password.isEmpty else {
            loginError = "请输入密码"
            return false
        }
        guard let root = APIClient.normalizeServer(serverAddress) else {
            loginError = "服务器地址格式不正确，例如 http://192.168.1.100:8000"
            return false
        }

        let anonymous = APIClient(baseURL: root.appendingPathComponent("api"), token: nil)
        do {
            let request = LoginRequest(username: username, password: password, clientName: "macOS")
            let payload = try APIClient.encode(request)
            let response: LoginResponse = try await anonymous.post("login", bodyData: payload)
            guard !response.token.isEmpty else {
                throw APIError.server(status: 200, detail: "登录成功但服务器没有返回 token")
            }

            let authenticated = APIClient(baseURL: root.appendingPathComponent("api"), token: response.token)
            let bootstrap: Bootstrap = try await authenticated.get("bootstrap")
            try KeychainStore.saveToken(response.token)

            token = response.token
            api = authenticated
            bootstrapCache = bootstrap
            displayName = bootstrap.user
            serverAddress = root.absoluteString
            loginUsername = username

            let defaults = UserDefaults.standard
            defaults.set(serverAddress, forKey: DefaultsKey.server)
            defaults.set(username, forKey: DefaultsKey.username)

            phase = .loggedIn
            dataRevision += 1
            return true
        } catch {
            loginError = error.localizedDescription
            return false
        }
    }

    func logout() async {
        if let api {
            do {
                let _: LogoutResponse = try await api.post("logout")
            } catch {
                // 本地会话仍需清除，服务端 Token 会在过期后失效。
            }
        }
        clearSession()
        loginError = nil
        phase = .loggedOut
    }

    /// 返回 nil 表示保存成功；返回字符串表示错误提示。
    func saveServerAddress(_ raw: String) async -> String? {
        guard let root = APIClient.normalizeServer(raw) else {
            return "服务器地址格式不正确，例如 http://192.168.1.100:8000"
        }
        let canonical = root.absoluteString
        guard canonical != serverAddress else {
            UserDefaults.standard.set(canonical, forKey: DefaultsKey.server)
            return nil
        }

        if let api {
            do {
                let _: LogoutResponse = try await api.post("logout")
            } catch {
                // 旧服务器不可达时忽略。
            }
        }

        clearSession()
        serverAddress = canonical
        UserDefaults.standard.set(canonical, forKey: DefaultsKey.server)
        loginError = "服务器地址已更新，请重新登录"
        phase = .loggedOut
        return nil
    }

    // MARK: - 数据请求

    func loadBootstrap() async throws -> Bootstrap {
        let client = try requireAPI()
        do {
            let bootstrap: Bootstrap = try await client.get("bootstrap")
            bootstrapCache = bootstrap
            return bootstrap
        } catch {
            throw recordIfUnauthorized(error)
        }
    }

    func loadHome(month: String) async throws -> HomeSummary {
        let client = try requireAPI()
        do {
            return try await client.get("home", query: [URLQueryItem(name: "month", value: month)])
        } catch {
            throw recordIfUnauthorized(error)
        }
    }

    func loadAccountTransactions(accountID: Int, month: String) async throws -> [AccountTransaction] {
        let client = try requireAPI()
        do {
            return try await client.get("accounts/\(accountID)/transactions",
                                        query: [URLQueryItem(name: "month", value: month)])
        } catch {
            throw recordIfUnauthorized(error)
        }
    }

    func createVoucher(_ request: VoucherCreateRequest, idempotencyKey: String) async throws -> VoucherCreateResponse {
        let client = try requireAPI()
        do {
            let payload = try APIClient.encode(request)
            let response: VoucherCreateResponse = try await client.post(
                "vouchers",
                bodyData: payload,
                idempotencyKey: idempotencyKey
            )
            dataRevision += 1
            return response
        } catch {
            throw recordIfUnauthorized(error)
        }
    }

    // MARK: - 私有

    private func requireAPI() throws -> APIClient {
        guard let api else {
            throw APIError.unauthorized("尚未登录")
        }
        return api
    }

    private func recordIfUnauthorized(_ error: Error) -> Error {
        if let apiError = error as? APIError, apiError.isUnauthorized {
            clearSession()
            loginError = apiError.localizedDescription
            phase = .loggedOut
        }
        return error
    }

    private func clearSession() {
        KeychainStore.deleteToken()
        token = nil
        api = nil
        displayName = nil
        bootstrapCache = nil
    }
}
