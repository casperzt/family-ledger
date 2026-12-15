import Foundation

enum APIError: LocalizedError {
    case invalidURL
    case network(String)
    case server(status: Int, detail: String)
    case unauthorized(String)
    case decoding(String)
    case encoding(String)

    var errorDescription: String? {
        switch self {
        case .invalidURL:
            return "服务器地址无效"
        case let .network(message):
            return message
        case let .server(_, detail):
            return detail.isEmpty ? "请求失败" : detail
        case let .unauthorized(detail):
            return detail.isEmpty ? "登录已过期，请重新登录" : detail
        case let .decoding(message), let .encoding(message):
            return message
        }
    }

    var isUnauthorized: Bool {
        if case .unauthorized = self { return true }
        return false
    }
}

struct APIClient {
    /// 形如 http://192.168.1.100:8000/api
    let baseURL: URL
    let token: String?

    private static let session: URLSession = {
        let configuration = URLSessionConfiguration.ephemeral
        configuration.timeoutIntervalForRequest = 30
        configuration.timeoutIntervalForResource = 60
        configuration.requestCachePolicy = .reloadIgnoringLocalCacheData
        configuration.httpCookieStorage = nil
        configuration.httpShouldSetCookies = false
        return URLSession(configuration: configuration)
    }()

    private static let encoder: JSONEncoder = {
        let encoder = JSONEncoder()
        encoder.keyEncodingStrategy = .convertToSnakeCase
        return encoder
    }()

    private static let decoder: JSONDecoder = {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        return decoder
    }()

    // MARK: - 请求

    func get<T: Decodable>(_ path: String, query: [URLQueryItem] = []) async throws -> T {
        try await perform("GET", path: path, query: query, bodyData: nil, idempotencyKey: nil)
    }

    func post<T: Decodable>(_ path: String,
                            bodyData: Data? = nil,
                            idempotencyKey: String? = nil) async throws -> T {
        try await perform("POST", path: path, query: [], bodyData: bodyData, idempotencyKey: idempotencyKey)
    }

    static func encode<Body: Encodable>(_ body: Body) throws -> Data {
        do {
            return try encoder.encode(body)
        } catch {
            throw APIError.encoding("无法生成请求内容：\(error.localizedDescription)")
        }
    }

    private func perform<T: Decodable>(_ method: String,
                                       path: String,
                                       query: [URLQueryItem],
                                       bodyData: Data?,
                                       idempotencyKey: String?) async throws -> T {
        let url = try makeURL(path: path, query: query)
        var request = URLRequest(url: url)
        request.httpMethod = method
        request.setValue("application/json", forHTTPHeaderField: "Accept")
        request.timeoutInterval = 30

        if let token, !token.isEmpty {
            request.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization")
        }
        if let bodyData {
            request.httpBody = bodyData
            request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        }
        if let idempotencyKey {
            request.setValue(idempotencyKey, forHTTPHeaderField: "Idempotency-Key")
        }

        let data: Data
        let response: URLResponse
        do {
            (data, response) = try await Self.session.data(for: request)
        } catch is CancellationError {
            throw CancellationError()
        } catch let error as URLError {
            if error.code == .cancelled {
                throw CancellationError()
            }
            throw APIError.network(Self.networkMessage(for: error))
        } catch {
            throw APIError.network("网络错误：\(error.localizedDescription)")
        }

        guard let httpResponse = response as? HTTPURLResponse else {
            throw APIError.network("服务器响应无效")
        }

        guard (200..<300).contains(httpResponse.statusCode) else {
            let detail = Self.errorDetail(from: data, status: httpResponse.statusCode)
            if httpResponse.statusCode == 401 {
                throw APIError.unauthorized(detail)
            }
            throw APIError.server(status: httpResponse.statusCode, detail: detail)
        }

        do {
            return try Self.decoder.decode(T.self, from: data)
        } catch {
            throw APIError.decoding("服务器返回的数据格式不正确：\(error.localizedDescription)")
        }
    }

    private func makeURL(path: String, query: [URLQueryItem]) throws -> URL {
        let trimmedBase = baseURL.absoluteString.hasSuffix("/")
            ? String(baseURL.absoluteString.dropLast())
            : baseURL.absoluteString
        let trimmedPath = path.hasPrefix("/") ? String(path.dropFirst()) : path
        guard var components = URLComponents(string: trimmedBase + "/" + trimmedPath) else {
            throw APIError.invalidURL
        }
        if !query.isEmpty {
            components.queryItems = query
        }
        guard let url = components.url else {
            throw APIError.invalidURL
        }
        return url
    }

    // MARK: - 地址规范化

    /// 接受 `192.168.1.100:8000`、`http://host:8001/`、`http://host:8001/api/v1` 等写法，
    /// 统一得到不含路径的服务器根地址。
    static func normalizeServer(_ raw: String) -> URL? {
        var text = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !text.isEmpty else { return nil }
        if !text.contains("://") {
            text = "http://" + text
        }
        guard var components = URLComponents(string: text),
              let scheme = components.scheme?.lowercased(),
              scheme == "http" || scheme == "https",
              let host = components.host,
              !host.isEmpty else {
            return nil
        }
        components.scheme = scheme
        components.path = ""
        components.query = nil
        components.fragment = nil
        guard var result = components.string else { return nil }
        while result.hasSuffix("/") {
            result.removeLast()
        }
        guard !result.isEmpty else { return nil }
        return URL(string: result)
    }

    // MARK: - 错误

    private static func networkMessage(for error: URLError) -> String {
        switch error.code {
        case .notConnectedToInternet:
            return "网络未连接，请检查网络设置"
        case .cannotConnectToHost, .cannotFindHost:
            return "无法连接服务器，请检查地址和局域网连接"
        case .timedOut:
            return "连接服务器超时，请稍后重试"
        case .secureConnectionFailed:
            return "安全连接失败"
        case .networkConnectionLost:
            return "网络连接已断开"
        default:
            return "网络错误：\(error.localizedDescription)"
        }
    }

    private static func errorDetail(from data: Data, status: Int) -> String {
        if let object = try? JSONSerialization.jsonObject(with: data),
           let dictionary = object as? [String: Any] {
            if let detail = dictionary["detail"] {
                if let text = detail as? String, !text.isEmpty {
                    return text
                }
                if let items = detail as? [[String: Any]] {
                    let messages = items.compactMap { item -> String? in
                        guard let message = item["msg"] as? String else { return nil }
                        if let location = item["loc"] as? [Any], location.count > 1 {
                            let field = location.dropFirst().map { String(describing: $0) }.joined(separator: ".")
                            return "\(field)：\(message)"
                        }
                        return message
                    }
                    if !messages.isEmpty {
                        return messages.joined(separator: "；")
                    }
                }
            }
            if let message = dictionary["message"] as? String, !message.isEmpty {
                return message
            }
        }
        if let text = String(data: data, encoding: .utf8)?
            .trimmingCharacters(in: .whitespacesAndNewlines),
           !text.isEmpty, text.count < 300 {
            return text
        }
        return "请求失败（HTTP \(status)）"
    }
}
