import Foundation
import Testing
@testable import BuferCore

struct WebLinkTests {
    @Test func acceptsOnlyPlainBrowserAddresses() {
        for value in ["https://example.org/a%20b?x=1&y=two#f", "http://127.0.0.1:8080/a",
                      "https://[::1]:81/", "http://localhost", "https://example.net:65535"] {
            #expect(WebLinks.validated(value)?.absoluteString == value)
        }
        let urls = WebLinks.extract("Сайт: (HTTPS://example.org/a(b)).\r\nhttps://example.org/a(b)! http://example.net/q?q=1.")
        #expect(urls.map(\.absoluteString) == ["https://example.org/a(b)", "http://example.net/q?q=1"])
    }

    @Test func rejectsUnsafeMalformedAndDisguisedAddresses() {
        let bad = ["file:///etc/hosts", "javascript:alert(1)", "data:text/html,test",
                   "https://a@b", "https://a:b@b", "http://test:0", "http://test:65536",
                   "https:///empty", "https://%61.t", "http://[xyz]/", "http://[::1]x/",
                   "http://a..b", "https://x/\\test", "https://x/%5c", "https://x/%00",
                   "https://x/%0A", "https://x/%zz", "https://x/%", "https://x/\u{202e}t",
                   "http://127.1", "http://192.168.01.2", "http://999.1.1.1", "http://-test.edu"]
        for value in bad { #expect(WebLinks.validated(value) == nil) }
        #expect(WebLinks.extract("prefixhttps://example.test/").isEmpty)
        #expect(WebLinks.extract("https://a.test/ and \u{202e}").isEmpty)
        #expect(WebLinks.extract("https://a.test/" + String(repeating: "a", count: 2100)).isEmpty)
        #expect(WebLinks.extract((0...12).map { "https://example.org/\($0)" }.joined(separator: " ")).count == 8)
    }

    @Test func rejectsNoncanonicalNumericAuthoritiesWithoutTreatingDNSNamesAsAddresses() {
        let noncanonical = ["https://0xc0.0.2.1/", "https://0xc0000201/", "https://0Xc0.0x0.0x2.1/",
                            "https://0300.0.2.1/", "https://3221225985/", "https://192.0.513/"]
        for value in noncanonical { #expect(WebLinks.validated(value) == nil) }
        #expect(WebLinks.extract(noncanonical.joined(separator: " ")).isEmpty)
        let plain = ["https://0xc0.0.2.1.example.org/", "https://example.org", "https://192.0.2.1/",
                     "https://[2001:db8::1]/"]
        for value in plain { #expect(WebLinks.validated(value)?.absoluteString == value) }
        #expect(WebLinks.extract(plain.joined(separator: " ")).map(\.absoluteString) == plain)
    }
}
