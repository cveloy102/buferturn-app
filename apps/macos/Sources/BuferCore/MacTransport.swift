#if os(macOS)
import Foundation

private final class NoRedirect: NSObject, URLSessionTaskDelegate {
    func urlSession(_ session: URLSession, task: URLSessionTask,
                    willPerformHTTPRedirection response: HTTPURLResponse,
                    newRequest request: URLRequest,
                    completionHandler: @escaping (URLRequest?) -> Void) {
        completionHandler(nil)
    }
}

public enum MacTransport {
    static func configuration() -> URLSessionConfiguration {
        let config = URLSessionConfiguration.ephemeral
        config.urlCache = nil
        config.urlCredentialStorage = nil
        config.httpCookieStorage = nil
        config.timeoutIntervalForResource = 35
        config.httpShouldSetCookies = false
        return config
    }

    public static func fetch(_ request: URLRequest, limit: Int) async throws -> (Int, Data) {
        let delegate = NoRedirect()
        let session = URLSession(configuration: configuration(), delegate: delegate, delegateQueue: nil)
        defer { session.invalidateAndCancel() }
        return try await read(request, limit: limit, session: session, delegate: delegate)
    }

    static func read(_ request: URLRequest, limit: Int, session: URLSession,
                     delegate: URLSessionTaskDelegate) async throws -> (Int, Data) {
        // URLSession.AsyncBytes uses a per-task delegate. Install the same redirect
        // policy there, not only on the owning session.
        let (bytes, response) = try await session.bytes(for: request, delegate: delegate)
        guard let http = response as? HTTPURLResponse, http.url == request.url else {
            throw Problem.invalidResponse
        }
        guard (200...299).contains(http.statusCode) else { return (http.statusCode, Data()) }
        let encoding = http.value(forHTTPHeaderField: "Content-Encoding")?.lowercased()
        guard encoding == nil || encoding == "identity",
              response.expectedContentLength <= Int64(limit) else { throw Problem.invalidResponse }
        var result = Data()
        for try await byte in bytes {
            guard result.count < limit else { throw Problem.invalidResponse }
            result.append(byte)
        }
        return (http.statusCode, result)
    }
}
#endif
