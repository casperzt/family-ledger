import Foundation

// MARK: - 登录 / 会话

struct LoginRequest: Encodable {
    let username: String
    let password: String
    let clientName: String
}

struct LoginResponse: Decodable {
    let ok: Bool?
    let token: String
    let expiresAt: String?
    let tokenType: String?
}

struct LogoutResponse: Decodable {
    let ok: Bool?
}

// MARK: - Bootstrap

struct Bootstrap: Decodable {
    let user: String?
    let ledgerId: Int?
    let accounts: [LedgerAccount]
    let categories: [LedgerCategory]
}

struct LedgerAccount: Identifiable, Decodable, Hashable {
    let id: Int
    let code: String
    let parentId: Int?
    let name: String
    let kind: String
    let isSystem: Bool
    let active: Bool
    let deletedAt: String?

    enum CodingKeys: String, CodingKey {
        case id
        case code
        case parentId
        case name
        case kind
        case isSystem
        case active
        case deletedAt
    }

    init(from decoder: Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        id = try container.decode(Int.self, forKey: .id)
        code = try container.decode(String.self, forKey: .code)
        parentId = try container.decodeIfPresent(Int.self, forKey: .parentId)
        name = try container.decode(String.self, forKey: .name)
        kind = try container.decode(String.self, forKey: .kind)
        isSystem = container.flexibleBool(forKey: .isSystem) ?? false
        active = container.flexibleBool(forKey: .active) ?? true
        deletedAt = try container.decodeIfPresent(String.self, forKey: .deletedAt)
    }
}

struct LedgerCategory: Identifiable, Decodable, Hashable {
    let id: Int
    let code: String
    let parentId: Int?
    let name: String
    let kind: String
    let isSystem: Bool
    let active: Bool
    let deletedAt: String?

    enum CodingKeys: String, CodingKey {
        case id
        case code
        case parentId
        case name
        case kind
        case isSystem
        case active
        case deletedAt
    }

    init(from decoder: Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        id = try container.decode(Int.self, forKey: .id)
        code = try container.decode(String.self, forKey: .code)
        parentId = try container.decodeIfPresent(Int.self, forKey: .parentId)
        name = try container.decode(String.self, forKey: .name)
        kind = try container.decode(String.self, forKey: .kind)
        isSystem = container.flexibleBool(forKey: .isSystem) ?? false
        active = container.flexibleBool(forKey: .active) ?? true
        deletedAt = try container.decodeIfPresent(String.self, forKey: .deletedAt)
    }
}

// MARK: - 首页 / 账户流水

struct HomeSummary: Decodable {
    let month: String
    let assetsFen: Int
    let liabilitiesFen: Int
    let netAssetsFen: Int
    let incomeFen: Int
    let expenseFen: Int
    let surplusFen: Int
    let accounts: [AccountBalance]
}

struct AccountBalance: Identifiable, Decodable {
    let id: Int
    let code: String
    let parentId: Int?
    let name: String
    let kind: String
    let balanceFen: Int
}

struct Voucher: Identifiable, Decodable {
    let id: Int
    let txnDate: String
    let kind: String
    let amountFen: Int
    let memo: String?
}

struct JournalLine: Decodable {
    let accountId: Int?
    let categoryNameSnapshot: String?
    let accountNameSnapshot: String?
    let amountFen: Int
}

struct AccountTransaction: Decodable, Identifiable {
    let voucher: Voucher
    let lines: [JournalLine]
    let balanceAfterFen: Int

    var id: Int { voucher.id }
}

// MARK: - 创建凭证

struct VoucherCreateRequest: Encodable {
    let txnDate: String
    let periodMonth: String
    let kind: String
    let amountFen: Int
    let accountId: Int
    let categoryId: Int?
    let toAccountId: Int?
    let memo: String?
}

struct VoucherCreateResponse: Decodable {
    let id: Int
    let message: String
}

// MARK: - 解码辅助

private extension KeyedDecodingContainer {
    /// FastAPI/SQLite 可能把布尔值序列化成 0/1，这里兼容 Bool、Int、String。
    func flexibleBool(forKey key: Key) -> Bool? {
        if let value = try? decodeIfPresent(Bool.self, forKey: key) {
            return value
        }
        if let value = try? decodeIfPresent(Int.self, forKey: key) {
            return value != 0
        }
        if let value = try? decodeIfPresent(String.self, forKey: key) {
            let normalized = value.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
            return normalized == "1" || normalized == "true" || normalized == "yes"
        }
        return nil
    }
}
