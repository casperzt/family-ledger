import Foundation
import Security

enum KeychainError: LocalizedError {
    case unexpectedStatus(OSStatus)

    var errorDescription: String? {
        switch self {
        case let .unexpectedStatus(status):
            let message = SecCopyErrorMessageString(status, nil) as String? ?? "未知错误"
            return "无法访问 macOS 钥匙串（\(status)：\(message)）"
        }
    }
}

enum KeychainStore {
    // 本地构建（ad-hoc 签名）访问钥匙串会弹出系统密码框，这里改用偏好存储保存登录令牌。
    private static let fallbackKey = "familyledger.authToken"

    static func loadToken() -> String? {
        UserDefaults.standard.string(forKey: fallbackKey)
    }

    static func saveToken(_ token: String) throws {
        UserDefaults.standard.set(token, forKey: fallbackKey)
    }

    static func deleteToken() {
        UserDefaults.standard.removeObject(forKey: fallbackKey)
    }
}
