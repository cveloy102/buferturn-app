import Foundation
#if canImport(FoundationNetworking)
import FoundationNetworking
#endif
#if canImport(Darwin)
import Darwin
#elseif canImport(Glibc)
import Glibc
#endif
#if canImport(CryptoKit)
import CryptoKit
#else
import Crypto
#endif

extension Data {
    var base64URL: String {
        base64EncodedString().replacingOccurrences(of: "+", with: "-")
            .replacingOccurrences(of: "/", with: "_").replacingOccurrences(of: "=", with: "")
    }
}

private func decodeSecrets(_ value: String, prefix: String) throws -> (Data, Data) {
    guard value.utf8.count == 91 else { throw Problem.invalidCode }
    let parts = value.split(separator: ".", omittingEmptySubsequences: false)
    guard parts.count == 3, parts[0] == prefix else { throw Problem.invalidCode }
    func decode(_ slice: Substring) throws -> Data {
        guard slice.utf8.count == 43 else { throw Problem.invalidCode }
        let base64 = String(slice).replacingOccurrences(of: "-", with: "+")
            .replacingOccurrences(of: "_", with: "/") + "="
        guard let data = Data(base64Encoded: base64), data.count == 32, data.base64URL == slice
        else { throw Problem.invalidCode }
        return data
    }
    guard parts[1] != parts[2] else { throw Problem.invalidCode }
    return try (decode(parts[1]), decode(parts[2]))
}

private func derived(_ label: String, _ secret: Data) -> Data {
    Data(SHA256.hash(data: Data(label.utf8) + secret))
}

private func validAuthority(_ server: String) -> Bool {
    guard server.prefix(8).lowercased() == "https://" else { return false }
    let authority = server.dropFirst(8).prefix { $0 != "/" }
    func validPort(_ suffix: Substring) -> Bool {
        guard !suffix.isEmpty else { return true }
        let digits = suffix.dropFirst()
        return suffix.first == ":" && !digits.isEmpty && digits.allSatisfy(\.isNumber)
            && (1...65535).contains(Int(digits) ?? 0)
    }
    if authority.first == "[" {
        guard let close = authority.firstIndex(of: "]") else { return false }
        let ip = String(authority[..<close].dropFirst())
        var address = in6_addr()
        return inet_pton(AF_INET6, ip, &address) == 1 && validPort(authority[authority.index(after: close)...])
    }
    let value = authority.prefix { $0 != ":" }
    guard validPort(authority.dropFirst(value.count)) else { return false }
    let domain = value.hasSuffix(".") ? value.dropLast() : value
    guard !domain.isEmpty, domain.count <= 253 else { return false }
    return domain.split(separator: ".", omittingEmptySubsequences: false).allSatisfy { part in
        (1...63).contains(part.count) && part.first != "-" && part.last != "-"
            && part.allSatisfy { $0.isLetter || $0.isNumber || $0 == "-" }
    }
}

public struct Pairing {
    public let base: URL
    /// Device secret for local Keychain persistence only. Never accepted by the onboarding UI.
    public let code: String
    let token: String
    private let key: SymmetricKey
    var digest: String {
        SHA256.hash(data: Data(token.utf8)).map { String(format: "%02x", $0) }.joined()
    }
    public var fingerprint: String { String(digest.prefix(12)) }

    public init(server: String, code: String) throws {
        guard !server.isEmpty, server.utf8.count <= 2048,
              server.utf8.allSatisfy({ (33...126).contains($0) }),
              !server.contains("\\"), !server.contains("%"),
              validAuthority(server),
              let parts = URLComponents(string: server),
              parts.scheme?.lowercased() == "https",
              let host = parts.host, !host.isEmpty,
              parts.user == nil, parts.password == nil, parts.query == nil, parts.fragment == nil,
              (1...65535).contains(parts.port ?? 443),
              parts.path.allSatisfy({ $0.isLetter || $0.isNumber || "._~/-".contains($0) }),
              parts.path.split(separator: "/").allSatisfy({ $0 != ".." && $0 != "." }),
              let base = parts.url else { throw Problem.invalidServer }
        do { try Clip(kind: .text, payload: Data(server.utf8)).checkForSecret() }
        catch { throw Problem.invalidServer }
        let (encryption, device) = try decodeSecrets(code, prefix: "dt2")
        self.base = base
        self.code = code
        token = derived("clipturn/auth/v1:", device).base64URL
        key = SymmetricKey(data: derived("clipturn/enc/v1:", encryption))
    }

    func seal(_ clip: Clip, id: String, nonce: AES.GCM.Nonce = AES.GCM.Nonce()) throws -> Data {
        guard Metadata.validID(id) else { throw Problem.invalid }
        try clip.checkForSecret()
        let encrypted = try AES.GCM.seal(Data([clip.kind.rawValue]) + clip.payload, using: key,
                                         nonce: nonce, authenticating: Data("clipturn/v1/\(id)".utf8))
        guard let combined = encrypted.combined else { throw Problem.integrity }
        return combined
    }

    func open(_ envelope: Data, id: String) throws -> Clip {
        guard Metadata.validID(id), (30...Limits.maxEnvelope).contains(envelope.count) else {
            throw Problem.invalidResponse
        }
        let plaintext: Data
        do {
            let box = try AES.GCM.SealedBox(combined: envelope)
            plaintext = try AES.GCM.open(box, using: key, authenticating: Data("clipturn/v1/\(id)".utf8))
        } catch { throw Problem.integrity }
        guard let byte = plaintext.first, let kind = Kind(rawValue: byte) else { throw Problem.invalid }
        let clip = try Clip(kind: kind, payload: plaintext.dropFirst())
        try clip.checkForSecret()
        return clip
    }
}

/// A one-time invite (E, I) authorizes a fresh per-device bearer (D).
/// Only derived credentials are sent. Retain the same instance across a lost response
/// so the server can recognize the original PUT and return 204.
public struct Enrollment {
    private let device: Pairing
    private let inviteToken: String
    public var base: URL { device.base }

    public init(server: String, invitation: String) throws {
        let random = SymmetricKey(size: .bits256).withUnsafeBytes { Data($0) }
        try self.init(server: server, invitation: invitation, random: random)
    }

    init(server: String, invitation: String, random: Data) throws {
        guard random.count == 32 else { throw Problem.invalidCode }
        let (encryption, invite) = try decodeSecrets(invitation, prefix: "ct2")
        device = try Pairing(server: server, code: "dt2." + encryption.base64URL + "." + random.base64URL)
        inviteToken = derived("clipturn/pair/v2:", invite).base64URL
    }

    public func activate(perform: Relay.Transport) async throws -> Pairing {
        let endpoint = device.base.appendingPathComponent("v1").appendingPathComponent("device")
        var request = URLRequest(url: endpoint, cachePolicy: .reloadIgnoringLocalCacheData, timeoutInterval: 15)
        request.httpMethod = "PUT"
        request.httpShouldHandleCookies = false
        request.setValue("Bearer " + inviteToken, forHTTPHeaderField: "Authorization")
        request.setValue("application/octet-stream", forHTTPHeaderField: "Content-Type")
        request.setValue("identity", forHTTPHeaderField: "Accept-Encoding")
        request.httpBody = Data(device.digest.utf8)
        let (status, data) = try await perform(request, 1024)
        switch status {
        case 201, 204:
            guard data.count <= 1024 else { throw Problem.invalidResponse }
            return device
        case 401, 403: throw Problem.expiredInvitation
        case 429, 500..<600: throw Problem.unavailable
        default: throw Problem.invalidResponse
        }
    }
}
