import Foundation
import Security

enum RivelleAPIError: LocalizedError {
    case invalidResponse
    case server(Int, String)
    case offline

    var status: Int? {
        switch self {
        case let .server(code, _): return code
        default: return nil
        }
    }
    var errorDescription: String? {
        switch self {
        case .invalidResponse: "Rivelle sent back an unexpected response. Please try again."
        case let .server(_, message): message
        case .offline: "Couldn't reach Rivelle. Check your internet connection."
        }
    }
}

@MainActor
final class APIClient {
    static let baseURL = URL(string: "https://rivelletimetables.com/api/")!
    private(set) var token: String?
    private let session: URLSession
    private let decoder: JSONDecoder = {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        decoder.dateDecodingStrategy = .iso8601
        return decoder
    }()
    private let encoder: JSONEncoder = {
        let encoder = JSONEncoder()
        encoder.keyEncodingStrategy = .convertToSnakeCase
        encoder.dateEncodingStrategy = .iso8601
        return encoder
    }()

    init(session: URLSession = .shared) { self.session = session }
    func setToken(_ value: String?) { token = value }

    func get<Response: Decodable>(_ path: String, query: [URLQueryItem] = []) async throws -> Response {
        try await send(path, method: "GET", query: query)
    }

    func post<Response: Decodable, Body: Encodable>(_ path: String, body: Body) async throws -> Response {
        try await send(path, method: "POST", bodyData: encoder.encode(body))
    }

    func post<Response: Decodable>(_ path: String) async throws -> Response {
        try await send(path, method: "POST")
    }

    private func send<Response: Decodable>(
        _ path: String,
        method: String,
        query: [URLQueryItem] = [],
        bodyData: Data? = nil
    ) async throws -> Response {
        var components = URLComponents(url: Self.baseURL.appending(path: path), resolvingAgainstBaseURL: false)
        if !query.isEmpty { components?.queryItems = query }
        guard let url = components?.url else { throw RivelleAPIError.invalidResponse }
        var request = URLRequest(url: url)
        request.httpMethod = method
        request.timeoutInterval = 30
        request.setValue("application/json", forHTTPHeaderField: "Accept")
        if let token { request.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization") }
        if let bodyData {
            request.setValue("application/json", forHTTPHeaderField: "Content-Type")
            request.httpBody = bodyData
        }

        let data: Data
        let response: URLResponse
        do { (data, response) = try await session.data(for: request) }
        catch { throw RivelleAPIError.offline }
        guard let http = response as? HTTPURLResponse else { throw RivelleAPIError.invalidResponse }
        guard (200..<300).contains(http.statusCode) else {
            let detail = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any]
            let message = detail?["detail"] as? String ?? Self.fallbackMessage(for: http.statusCode)
            throw RivelleAPIError.server(http.statusCode, message)
        }
        if Response.self == EmptyResponse.self, data.isEmpty { return EmptyResponse() as! Response }
        do { return try decoder.decode(Response.self, from: data) }
        catch { throw RivelleAPIError.invalidResponse }
    }

    private static func fallbackMessage(for code: Int) -> String {
        switch code {
        case 401: "Please sign in again."
        case 403: "Your account can't do that for this school."
        case 429: "Too many tries. Wait a few minutes and try again."
        default: "Something went wrong (\(code)). Please try again."
        }
    }
}

struct EmptyResponse: Decodable {}
struct LoginRequest: Encodable { let email: String; let password: String }
struct ForgotPasswordRequest: Encodable { let email: String }
struct TokenResponse: Decodable { let accessToken: String; let user: User }
struct TermsRequest: Encodable { let version: String }

final class SecureTokenStore {
    private let service = "com.rivelle.ios"
    private let account = "access-token"

    func read() -> String? {
        let query: [String: Any] = [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: service,
            kSecAttrAccount as String: account,
            kSecReturnData as String: true,
            kSecMatchLimit as String: kSecMatchLimitOne,
        ]
        var result: CFTypeRef?
        guard SecItemCopyMatching(query as CFDictionary, &result) == errSecSuccess,
              let data = result as? Data else { return nil }
        return String(data: data, encoding: .utf8)
    }

    func write(_ token: String?) {
        let key: [String: Any] = [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: service,
            kSecAttrAccount as String: account,
        ]
        SecItemDelete(key as CFDictionary)
        guard let token, let data = token.data(using: .utf8) else { return }
        var item = key
        item[kSecValueData as String] = data
        item[kSecAttrAccessible as String] = kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly
        SecItemAdd(item as CFDictionary, nil)
    }
}
