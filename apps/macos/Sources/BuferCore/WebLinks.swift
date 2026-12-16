import Foundation
#if canImport(Darwin)
import Darwin
#elseif canImport(Glibc)
import Glibc
#endif

/// Same conservative policy as the Android and Linux clients. Parsing never performs I/O.
public enum WebLinks {
    private static let candidate = try! NSRegularExpression(
        pattern: #"(?i)(?<![a-z0-9._%+:/\\-])https?://[^ \r\n<>"'\x60]+"#)
    private static let controls = try! NSRegularExpression(
        pattern: #"[\x00-\x09\x0b\x0c\x0e-\x1f\x7f-\x9f\u061c\u200b\u200e\u200f\u202a-\u202e\u2066-\u2069]|\r(?!\n)"#)
    private static let invalidEscape = try! NSRegularExpression(
        pattern: #"(?i)%(?![0-9a-f]{2})|%(?:[01][0-9a-f]|7f|5c)"#)
    private static let allowed = CharacterSet(charactersIn: "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789:/?#[]@!$&()*+,;=%._~-")

    /// Reject user info, non-web schemes, ambiguous authorities, encoded control
    /// characters and any URI Foundation would silently rewrite for us.
    public static func validated(_ value: String) -> URL? {
        guard (1...2048).contains(value.utf8.count),
              value.unicodeScalars.allSatisfy(allowed.contains),
              invalidEscape.firstMatch(in: value, range: NSRange(location: 0, length: value.utf8.count)) == nil,
              let prefix = value.range(of: "://") else { return nil }
        let scheme = value[..<prefix.lowerBound].lowercased()
        guard scheme == "http" || scheme == "https" else { return nil }
        let authority = value[prefix.upperBound...].prefix { !"/?#".contains($0) }
        let suffix: Substring
        if authority.first == "[" {
            guard let close = authority.firstIndex(of: "]") else { return nil }
            let ip = String(authority[..<close].dropFirst())
            var v6 = in6_addr()
            guard inet_pton(AF_INET6, ip, &v6) == 1 else { return nil }
            suffix = authority[authority.index(after: close)...]
        } else {
            let host = authority.prefix { $0 != ":" }
            let domain = host.last == "." ? host.dropLast() : host
            let labels = domain.split(separator: ".", omittingEmptySubsequences: false)
            guard (1...253).contains(domain.count), labels.allSatisfy({ part in
                (1...63).contains(part.count) && part.first != "-" && part.last != "-"
                    && part.allSatisfy { $0.isLetter || $0.isNumber || $0 == "-" }
            }) else { return nil }
            // Browsers can reinterpret a host made entirely of numeric
            // labels as IPv4, including a hexadecimal or mixed notation.
            // Keep normal DNS names intact, even if a subdomain looks numeric.
            if labels.allSatisfy(isNumericHostLabel) {
                guard labels.count == 4, labels.allSatisfy({
                    ($0.count == 1 || $0.first != "0") && UInt8($0) != nil
                }) else { return nil }
            }
            suffix = authority.dropFirst(host.count)
        }
        if !suffix.isEmpty {
            let port = suffix.dropFirst()
            guard suffix.first == ":", (1...5).contains(port.count), port.allSatisfy(\.isNumber),
                  (1...65535).contains(Int(port) ?? 0) else { return nil }
        }
        let normalized = scheme + value[prefix.lowerBound...]
        guard let parts = URLComponents(string: normalized),
              parts.user == nil, parts.password == nil, parts.host?.isEmpty == false,
              !parts.percentEncodedPath.contains("["), !parts.percentEncodedPath.contains("]"),
              let url = parts.url, url.absoluteString == normalized else { return nil }
        return url
    }

    private static func isNumericHostLabel(_ label: Substring) -> Bool {
        if label.allSatisfy(\.isNumber) { return true }
        guard label.hasPrefix("0x") || label.hasPrefix("0X") else { return false }
        let digits = label.dropFirst(2)
        return !digits.isEmpty && digits.utf8.allSatisfy { byte in
            (48...57).contains(byte) || (65...70).contains(byte) || (97...102).contains(byte)
        }
    }

    private static func clean(_ raw: String) -> String {
        var excess: [Character: Int] = [")": 0, "]": 0, "}": 0]
        let closers: [Character: Character] = ["(": ")", "[": "]", "{": "}"]
        for c in raw {
            if let close = closers[c] { excess[close, default: 0] -= 1 }
            else if excess[c] != nil { excess[c, default: 0] += 1 }
        }
        var result = raw[...]
        while let last = result.last {
            if ".,;!".contains(last) { result = result.dropLast() }
            else if excess[last, default: 0] > 0 {
                excess[last, default: 0] -= 1
                result = result.dropLast()
            } else { break }
        }
        return String(result)
    }

    public static func extract(_ text: String) -> [URL] {
        let range = NSRange(location: 0, length: text.utf16.count)
        guard controls.firstMatch(in: text, range: range) == nil else { return [] }
        var links: [URL] = []
        let raw = text as NSString
        candidate.enumerateMatches(in: text, range: range) { match, _, stop in
            guard let match, match.range.length <= 2064,
                  let link = validated(clean(raw.substring(with: match.range))),
                  !links.contains(link) else { return }
            links.append(link)
            if links.count >= 8 { stop.pointee = true }
        }
        return links
    }
}
